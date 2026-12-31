'use strict';
'require baseclass';
'require fs';
'require poll';
'require rpc';

const command = '/usr/bin/ruantiblock';
const getInit = rpc.declare({ object: 'luci', method: 'getInitList', params: [ 'name' ], expect: { '': {} } });
const setInit = rpc.declare({ object: 'luci', method: 'setInitAction', params: [ 'name', 'action' ], expect: { result: false } });

return baseclass.extend({
	async init(name, action) {
		if (!await setInit(name, action))
			throw new Error(_('Service command failed: %s %s').format(name, action));
	},

	render(readonly, refreshStats) {
		const labels = [ _('Running'), _('Service error'), _('Stopped'), _('Starting'), _('Updating lists') ];
		const status = E('strong', { 'role': 'status' }, _('Reading service status…'));
		const actions = E('div', { 'class': 'ruab-actions' }, [ status ]);
		const result = E('div', { 'role': 'status', 'style': 'overflow-wrap:anywhere;white-space:pre-wrap' });
		let busy = false, previous, serial = 0;

		function button(label, action, style) {
			const node = E('button', {
				'type': 'button', 'class': 'btn ' + style, 'disabled': true,
				'click': async () => {
					if (busy || readonly)
						return;
					busy = true;
					for (const b of actions.querySelectorAll('button'))
						b.disabled = true;
					node.classList.add('spinning');
					result.textContent = '';
					try {
						await action();
					} catch (err) {
						result.className = 'alert-message error';
						result.textContent = err.message;
					} finally {
						node.classList.remove('spinning');
						busy = false;
						await refresh();
					}
				}
			}, label);
			actions.append(node);
			return node;
		}

		async function run(action) {
			const output = await fs.exec_direct('/usr/libexec/ruantiblock-luci', [ action ], 'text');
			const lines = output.trim().split('\n');
			const code = lines.pop();
			const messages = lines.join('\n').trim();
			if (code !== '0')
				throw new Error(messages || _('Command failed. Check the system log.'));
			result.className = 'cbi-value-description';
			result.textContent = messages || (action === 'update' ? _('Lists updated.') : '');
			if (action === 'update' || action === 'restart')
				await refreshStats();
		}

		const start = button(_('Start'), () => run('start'), 'cbi-button-apply');
		const stop = button(_('Stop'), () => run('stop'), 'cbi-button-reset');
		const restart = button(_('Restart'), () => run('restart'), 'cbi-button-action');
		const update = button(_('Update lists'), () => run('update'), 'cbi-button-save');
		const boot = button(_('Enable at boot'), () => this.init('ruantiblock', boot.dataset.action), 'cbi-button-action');

		async function refresh() {
			if (busy)
				return;
			const id = ++serial;
			try {
				const [response, init] = await Promise.all([
					fs.exec(command, [ 'raw-status' ]),
					L.resolveDefault(getInit('ruantiblock'), {})
				]);
				if (busy || id !== serial)
					return;
				const code = response.code;
				const locked = readonly || code === 3 || code === 4;
				status.textContent = code === 1 && response.stderr ? response.stderr : labels[code] || labels[1];
				start.disabled = locked || code !== 2;
				stop.disabled = restart.disabled = update.disabled = locked || code !== 0;
				boot.disabled = locked || !init.ruantiblock;
				if (init.ruantiblock) {
					boot.dataset.action = init.ruantiblock.enabled ? 'disable' : 'enable';
					boot.textContent = init.ruantiblock.enabled ? _('Disable at boot') : _('Enable at boot');
				}
				if (previous != null && previous !== code && (code === 0 || code === 2))
					refreshStats();
				previous = code;
			} catch (err) {
				if (id === serial && !busy)
					status.textContent = _('Cannot read service status: %s').format(err.message);
			}
		}
		refresh();
		poll.add(refresh, 5);
		return E('div', { 'class': 'cbi-section' }, [ actions, result ]);
	}
});
