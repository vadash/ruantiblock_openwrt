'use strict';
'require baseclass';
'require fs';
'require view.ruantiblock.service as service';

const path = '/etc/crontabs/root';
const task = /^\s*(?:[\d*,\/-]+\s+){5}\/usr\/bin\/ruantiblock\s+update\s*$/;

async function readCron() {
	try {
		return (await fs.read(path)).split('\n');
	} catch (err) {
		if (err.name === 'NotFoundError')
			return [];
		throw err;
	}
}

return baseclass.extend({
	render(readonly) {
		const current = E('div', { 'role': 'status', 'style': 'white-space:pre-wrap;overflow-wrap:anywhere' });
		const error = E('div', { 'role': 'alert' });
		const interval = E('select', { 'class': 'cbi-input-select', 'aria-label': _('Interval') }, [
			E('option', { 'value': '0' }, _('Daily')),
			E('option', { 'value': '1' }, _('Hourly'))
		]);
		for (const n of [ 2, 4, 6, 8, 10, 12 ])
			interval.append(E('option', { 'value': String(n) }, _('Every %s hours').format(n)));
		for (const n of [ 2, 3, 4, 5, 6, 7, 14, 28 ])
			interval.append(E('option', { 'value': String(-n) }, _('Every %s days of the month').format(n)));

		const hour = E('select', { 'class': 'cbi-input-select', 'aria-label': _('Hour') });
		const minute = E('select', { 'class': 'cbi-input-select', 'aria-label': _('Minute') });
		for (let n = 0; n < 60; n++) {
			const make = () => E('option', { 'value': String(n) }, String(n).padStart(2, '0'));
			if (n < 24)
				hour.append(make());
			minute.append(make());
		}
		interval.onchange = () => { hour.disabled = +interval.value > 0; };
		const save = E('button', { 'type': 'button', 'class': 'btn cbi-button-save', 'disabled': true }, _('Set schedule'));
		const remove = E('button', { 'type': 'button', 'class': 'btn cbi-button-reset', 'disabled': true }, _('Remove schedule'));
		const editor = E('details', {}, [
			E('summary', {}, _('Change schedule')),
			E('p', {}, _('Uses router time. Changes take effect immediately and replace existing Ruantiblock update schedules.')),
			E('div', { 'class': 'ruab-actions' }, [ interval, hour, ':', minute ]),
			E('div', { 'class': 'ruab-actions', 'style': 'margin-top:.75rem' }, [ save, remove ])
		]);

		function show(lines) {
			const jobs = lines.filter(line => task.test(line));
			current.textContent = jobs.join('\n') || _('No scheduled updates');
			save.disabled = readonly;
			remove.disabled = readonly || !jobs.length;
		}
		function fail(err) {
			error.textContent = _('Cannot access the update schedule: %s').format(err.message);
		}
		async function change(add) {
			save.disabled = remove.disabled = true;
			error.textContent = '';
			try {
				const lines = (await readCron()).filter(line => !task.test(line));
				if (lines[lines.length - 1] === '')
					lines.pop();
				if (add) {
					const n = +interval.value;
					const h = n > 1 ? '*/' + n : n === 1 ? '*' : hour.value;
					const d = n < 0 ? '*/' + -n : '*';
					lines.push(`${minute.value} ${h} ${d} * * /usr/bin/ruantiblock update`);
				}
				await fs.write(path, lines.length ? lines.join('\n') + '\n' : '', 384);
				if (add)
					await service.init('cron', 'enable');
				await service.init('cron', 'restart');
				editor.open = false;
			} catch (err) {
				fail(err);
			} finally {
				await readCron().then(show, fail);
			}
		}
		save.onclick = () => change(true);
		remove.onclick = () => change(false);
		readCron().then(show, fail);
		return E('div', {}, readonly ? [ current, error ] : [ current, error, editor ]);
	}
});
