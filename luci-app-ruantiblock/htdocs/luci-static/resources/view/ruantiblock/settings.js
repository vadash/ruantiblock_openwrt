'use strict';
'require form';
'require fs';
'require network';
'require uci';
'require view';
'require view.ruantiblock.service as service';
'require view.ruantiblock.info as info';
'require view.ruantiblock.cron as cron';

function ipv4(value) {
	const parts = value.split('.');
	return parts.length === 4 && parts.every(n => /^(0|[1-9]\d{0,2})$/.test(n) && +n <= 255);
}

function validURL(value) {
	if (!/^https?:\/\/[^\s/]+\S*$/.test(value))
		return false;
	try {
		return !!new URL(value).hostname;
	} catch (err) {
		return false;
	}
}

function entries(section, tab, name, title, pending) {
	const path = '/etc/ruantiblock/' + name;
	const field = section.taboption(tab, form.TextValue, '_' + name, title,
		_('Enter one domain, IPv4 address or CIDR network per line. Start comments with #.'));
	field.rows = 8;
	field.monospace = true;
	field.placeholder = 'example.org\n192.0.2.1\n198.51.100.0/24';
	field.load = () => fs.read(path).catch(err => {
		if (err.name === 'NotFoundError')
			return '';
		throw err;
	});
	field.write = (sid, text) => {
		pending.set(path, text.replace(/\r\n/g, '\n').replace(/\n*$/, '\n'));
	};
	field.remove = sid => {
		if (field.cfgvalue(sid))
			pending.set(path, '');
	};
}

return view.extend({
	load() {
		return Promise.all([
			uci.load('ruantiblock'),
			L.resolveDefault(network.getHostHints(), null)
		]);
	},

	async render([, hosts]) {
		if (uci.get('ruantiblock', 'config', 'schema_version') !== '3')
			return E('p', { 'class': 'alert-message warning' },
				_('Ruantiblock needs a version 3 configuration. Complete migration before editing settings.'));

		const m = new form.Map('ruantiblock');
		const s = m.section(form.NamedSection, 'config', 'main');
		s.tab('settings', _('Settings'));
		s.tab('lists', _('Lists'), _('After applying changes, update the lists. If a download fails, the previous lists stay in use.'));
		s.tab('devices', _('Devices'), _('Choose a known device or enter an IPv4 address. Other devices follow the lists. Switching a rule off keeps its addresses.'));
		s.tab('bypass', _('Bypass'), _('Bypass destinations always go direct, even for devices set to always use Xray.'));
		s.tab('statistics', _('Statistics'));

		function flag(tab, key, title, help, enabled = false) {
			const option = s.taboption(tab, form.Flag, key, title, help);
			option.default = enabled ? '1' : '0';
			option.rmempty = false;
			return option;
		}

		let o = s.taboption('settings', form.Value, 't_proxy_port', _('Xray TPROXY port'),
			_('Use the same IPv4 port in Xray. Set the outbound mark to 255 to prevent loops.'));
		o.default = '1100';
		o.datatype = 'range(1,65535)';
		o.rmempty = false;
		flag('settings', 'proxy_local_clients', _('Apply lists to router traffic'));
		flag('settings', 'reject_quic', _('Reject QUIC'), _('Reject UDP port 443 for selected traffic so clients can retry over TCP.'), true);
		flag('settings', 't_proxy_allow_udp', _('Send UDP through Xray'), _('Selected TCP traffic always uses Xray. Rejected QUIC traffic is not forwarded.'));
		o = s.taboption('settings', form.Value, 'timeout_hours', _('IP lifetime (hours)'),
			_('Traffic to an address learned from DNS renews its lifetime.'));
		o.default = '24';
		o.datatype = 'range(1,1193)';
		o.rmempty = false;
		o = s.taboption('settings', form.Value, 'dnsmasq_confdir', _('Dnsmasq configuration directory'));
		o.placeholder = '/tmp/dnsmasq.d';
		flag('settings', 'enable_logging', _('Write to the system log'), null, true);
		flag('settings', 'update_at_startup', _('Update lists at startup'));
		o = s.taboption('settings', form.DummyValue, '_schedule', _('Scheduled updates'));
		o.renderWidget = () => cron.render(m.readonly);

		o = s.taboption('lists', form.ListValue, 'bllist_preset', _('Main list'));
		o.value('ruantiblock-fqdn', _('Ruantiblock domains and IP addresses'));
		o.value('ruantiblock-ip', _('Ruantiblock IP addresses only'));
		o.value('none', _('Use my lists only'));
		o.default = 'ruantiblock-fqdn';
		o.rmempty = false;
		flag('lists', 'enable_bllist_proxy', _('Download the main list through Xray'));
		const sources = s.taboption('lists', form.DynamicList, 'entries_remote', _('Remote lists'),
			_('Add each HTTP or HTTPS URL separately. Up to four lists download at once.'));
		sources.placeholder = 'https://example.org/list.txt';
		sources.validate = (sid, url) => !url || validURL(url) || _('Enter an HTTP or HTTPS URL.');
		flag('lists', 'enable_entries_remote_proxy', _('Download remote lists through Xray'));
		const pending = new Map();
		entries(s, 'lists', 'user_entries', _('Local list'), pending);

		const hints = new Map();
		if (hosts) {
			for (const [mac, name] of hosts.getMACHints()) {
				const ip = hosts.getIPAddrByMACAddr(mac);
				if (ip && ipv4(ip))
					hints.set(ip, name && name !== ip ? name : mac);
			}
		}
		function devices(key, title) {
			const list = s.taboption('devices', form.DynamicList, key, title);
			list.datatype = 'ip4addr("nomask")';
			list.placeholder = _('Enter an IPv4 address');
			for (const [ip, name] of hints)
				list.value(ip, E('span', {}, [ `${ip} (${name})` ]));
			return list;
		}
		const direct = flag('devices', 'enable_direct', _('Always go direct'), _('Skip Xray even for listed destinations.'));
		const directList = devices('direct_list', _('Direct devices'));
		const xray = flag('devices', 'enable_fproxy', _('Always use Xray'), _('Local, private and bypass destinations still go direct.'));
		const xrayList = devices('fproxy_list', _('Xray devices'));
		const conflictMessage = E('div', { 'role': 'alert', 'class': 'alert-message error', hidden: true });
		function deviceConflict() {
			const active = new Set(directList.formvalue('config') || []);
			const conflict = direct.formvalue('config') === '1' && xray.formvalue('config') === '1' &&
				(xrayList.formvalue('config') || []).find(ip => active.has(ip));
			conflictMessage.hidden = !conflict;
			conflictMessage.textContent = conflict ?
				_('Devices: %s is in both active lists. Remove it from one list or switch off one rule.').format(conflict) : '';
			return conflictMessage.textContent;
		}
		for (const field of [direct, xray, directList, xrayList])
			field.onchange = deviceConflict;

		flag('bypass', 'bypass_mode', _('Enable bypass'));
		o = s.taboption('bypass', form.Value, 'bypass_entries_dns', _('DNS server for bypass domains'),
			_('Leave empty for the default resolver or enter an IPv4 address with an optional #port.'));
		o.placeholder = '192.0.2.1#53';
		o.validate = (sid, value) => {
			if (!value)
				return true;
			const [ip, port, extra] = value.split('#');
			return (ipv4(ip) && extra == null && (port == null || (/^\d+$/.test(port) && +port > 0 && +port <= 65535))) ||
				_('Enter an IPv4 address or IPv4#port.');
		};
		entries(s, 'bypass', 'bypass_entries', _('Bypass destinations'), pending);

		const stats = info.render();
		o = s.taboption('statistics', form.DummyValue, '_statistics');
		o.renderWidget = () => stats.node;

		// Check complete lists before LuCI starts writing individual options and files.
		const parse = m.parse.bind(m);
		m.parse = async () => {
			const a = directList.formvalue('config') || [];
			const b = xrayList.formvalue('config') || [];
			if (!a.every(ipv4) || !b.every(ipv4))
				throw new TypeError(_('Enter a single IPv4 address for each device.'));
			const conflict = deviceConflict();
			if (conflict)
				throw new TypeError(conflict);
			if (!(sources.formvalue('config') || []).every(validURL))
				throw new TypeError(_('Enter an HTTP or HTTPS URL.'));
			pending.clear();
			await parse();
			await Promise.all(Array.from(pending, ([path, text]) => fs.write(path, text)));
			pending.clear();
		};

		const formNode = await m.render();
		formNode.querySelector('div[data-tab="devices"]').append(conflictMessage);
		deviceConflict();
		return E('div', { 'class': 'ruab' }, [
			E('style', {}, `
				.ruab .ruab-actions { display:flex; align-items:center; gap:.5rem; flex-wrap:wrap }
				.ruab .ruab-actions strong { margin-inline-end:auto }
				.ruab .ruab-actions .btn { margin:0; white-space:normal }
				.ruab .cbi-value-description { max-width:72ch }
				.ruab .cbi-value-field, .ruab .cbi-dynlist { min-width:0 }
				.ruab textarea, .ruab .cbi-dynlist { width:100% !important; max-width:48rem }
				.ruab .cbi-dynlist .item, .ruab .cbi-dynlist .item span, .ruab pre, .ruab td { white-space:normal; overflow-wrap:anywhere }
				.ruab pre { white-space:pre-wrap; max-height:24rem; overflow:auto }
				.ruab [data-tab="statistics"] .cbi-value-field { margin:0; width:100%; display:block }
				.ruab [data-tab="statistics"] .cbi-value-title:empty { display:none }
				.ruab .table { font-variant-numeric:tabular-nums }
				.ruab details { margin-block:1rem }
				.ruab summary { cursor:pointer; font-weight:600; padding-block:.5rem }
				.ruab :focus-visible { outline:2px solid currentColor; outline-offset:2px }
			`),
			E('h2', {}, _('Ruantiblock')),
			service.render(m.readonly, stats.refresh),
			formNode
		]);
	}
});
