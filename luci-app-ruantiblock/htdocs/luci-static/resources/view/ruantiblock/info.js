'use strict';
'require baseclass';
'require fs';

const labels = {
	c: _('Main networks'), i: _('Main IP addresses'), d: _('Resolved list domains'),
	uc: _('User networks'), ui: _('User IP addresses'),
	bi: _('Bypass networks and IP addresses'), bd: _('Resolved bypass domains'),
	direct: _('Direct devices'), fproxy: _('Xray devices')
};

function table(headers, rows) {
	const body = E('tbody');
	const node = E('table', { 'class': 'table' }, [
		E('thead', {}, E('tr', { 'class': 'tr table-titles' }, headers.map((label, i) =>
			E('th', { 'scope': 'col', 'class': i ? 'th right' : 'th left' }, label)))),
		body
	]);
	for (const row of rows) {
		body.append(E('tr', { 'class': 'tr' }, row.map((value, i) => {
			const cell = E('td', { 'class': i ? 'td right' : 'td left', 'data-title': headers[i] });
			cell.textContent = value;
			return cell;
		})));
	}
	return node;
}

function addresses(data, title) {
	const set = data.nftables.find(item => item.set);
	const items = set && set.set.elem || [];
	const details = E('details', {}, [ E('summary', {}, [ `${title} (${items.length})` ]) ]);
	if (!items.length) {
		details.append(E('p', {}, _('No addresses learned from DNS yet.')));
		return details;
	}
	const page = E('div');
	const prev = E('button', { 'type': 'button', 'class': 'btn' }, _('Previous'));
	const next = E('button', { 'type': 'button', 'class': 'btn' }, _('Next'));
	const range = E('span', { 'role': 'status' });
	const limit = 100;
	let offset = 0;
	function show(start) {
		offset = start;
		const rows = items.slice(start, start + limit).map(item => {
			const entry = item.elem || item;
			return [ entry.val || entry, entry.expires == null ? '-' : entry.expires ];
		});
		page.replaceChildren(table([ _('IPv4 address'), _('Time left (seconds)') ], rows));
		prev.disabled = start === 0;
		next.disabled = start + limit >= items.length;
		range.textContent = `${start + 1}–${start + rows.length} / ${items.length}`;
	}
	prev.onclick = () => show(offset - limit);
	next.onclick = () => show(offset + limit);
	details.addEventListener('toggle', () => show(0), { once: true });
	details.append(page);
	if (items.length > limit)
		details.append(E('div', { 'class': 'ruab-actions' }, [ prev, range, next ]));
	return details;
}

function statistics(data) {
	if (data.status === 'disabled')
		return E('p', {}, _('Start Ruantiblock to see statistics.'));
	if (data.status === 'error')
		throw new Error(_('Command failed. Check the system log.'));
	if (data.status !== 'enabled')
		throw new Error(_('Unexpected service response.'));

	const result = E('div');
	if (data.update_messages && data.update_messages.length) {
		const messages = E('pre', { 'class': 'alert-message warning' });
		messages.textContent = data.update_messages.join('\n');
		result.append(messages);
	}
	const update = data.last_blacklist_update;
	const rows = [];
	if (update.status) {
		result.append(E('p', {}, [ _('Last successful update: %s').format(update.date) ]));
		rows.push([ _('Main list'), update.cidr, update.ip, update.fqdn ]);
	}
	for (const item of data.user_entries)
		rows.push([ item.id === 'local' ? _('Local list') : item.id, item.cidr, item.ip, item.fqdn ]);
	result.append(rows.length ? table([ _('Source'), 'CIDR', 'IPv4', _('Domains') ], rows) :
		E('p', {}, _('Update the lists to see source counts.')));

	const counters = [];
	for (const item of data.rules.nftables) {
		if (!item.rule)
			continue;
		const expr = item.rule.expr;
		const match = expr.find(e => e.match && typeof e.match.right === 'string' && e.match.right.startsWith('@'));
		const count = expr.find(e => e.counter);
		if (match && count) {
			const name = match.match.right.slice(1);
			counters.push([ labels[name] || name, count.counter.packets, count.counter.bytes ]);
		}
	}
	if (counters.length)
		result.append(E('h3', {}, _('Traffic by rule')), table([ _('Rule'), _('Packets'), _('Bytes') ], counters));
	if (data.dnsmasq)
		result.append(addresses(data.dnsmasq, labels.d));
	if (data.dnsmasq_bypass)
		result.append(addresses(data.dnsmasq_bypass, labels.bd));
	return result;
}

async function readLog() {
	for (const path of [ '/sbin/logread', '/usr/sbin/logread', '/usr/libexec/logread-ubox' ]) {
		if (await L.resolveDefault(fs.stat(path), null))
			return fs.exec_direct(path, [ '-e', 'ruantiblock:' ], 'text');
	}
	throw new Error(_('Cannot find logread.'));
}

return baseclass.extend({
	render() {
		const status = E('span', { 'role': 'status' });
		const output = E('div');
		const log = E('pre', { 'tabindex': '0' });
		const logs = E('details', {}, [ E('summary', {}, _('System log')), log ]);
		const button = E('button', { 'class': 'btn cbi-button-action', 'type': 'button' }, _('Refresh'));
		const node = E('div', {}, [
			E('div', { 'class': 'ruab-actions' }, [ button, status ]), output, logs
		]);
		async function refreshLog() {
			if (!logs.open)
				return;
			log.textContent = _('Reading log…');
			try {
				log.textContent = await readLog() || _('No Ruantiblock messages in the system log.');
			} catch (err) {
				log.textContent = _('Cannot read system log: %s').format(err.message);
			}
		}
		let request = 0;
		async function refresh() {
			const id = ++request;
			button.disabled = true;
			status.textContent = _('Reading statistics…');
			refreshLog();
			try {
				const data = await fs.exec_direct('/usr/bin/ruantiblock', [ 'html-info' ], 'json');
				if (id === request) {
					output.replaceChildren(statistics(data));
					status.textContent = _('Read at %s').format(new Date().toLocaleTimeString());
				}
			} catch (err) {
				if (id === request)
					status.textContent = _('Cannot refresh statistics: %s').format(err.message);
			} finally {
				if (id === request)
					button.disabled = false;
			}
		}
		button.onclick = refresh;
		logs.ontoggle = refreshLog;
		refresh();
		return { node, refresh };
	}
});
