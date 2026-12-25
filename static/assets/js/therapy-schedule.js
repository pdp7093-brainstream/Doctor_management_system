const courseSchedule = (() => {
    const byId = id => document.getElementById(id);
    const first = byId('therapyStartInput');
    const start = byId('courseStartTime');
    const duration = byId('courseDuration');
    const count = byId('therapySessionsInput');
    const frequency = byId('therapyFrequencyInput');
    const slots = byId('courseSlots');
    const warning = byId('courseWarnings');
    const override = byId('courseOverride');
    const confirm = byId('bookAnyway');
    let timer, version = 0, records = [], currentRow;
    const pad = n => String(n).padStart(2, '0');
    const minutes = value => Number(value.slice(0, 2)) * 60 + Number(value.slice(3));
    const initial = Math.ceil(minutes(start.value || '10:00') / 15) * 15 % 1440;
    const defaultTime = pad(Math.floor(initial / 60)) + ':' + pad(initial % 60);
    const read = (row, key) => row.querySelector('[name="therapy_' + key + '[]"]').value;

    function range(value, length) {
        if (!value || !length) return '—';
        const from = minutes(value), until = from + Number(length);
        const clock = n => (Math.floor(n / 60) % 12 || 12) + ':' + pad(n % 60);
        const suffix = n => n % 1440 < 720 ? ' AM' : ' PM';
        return clock(from) + (suffix(from) === suffix(until) && until < 1440 ? '' : suffix(from))
            + '–' + clock(until) + suffix(until) + (until >= 1440 ? ' (+1 day)' : '');
    }

    function day(index) {
        if (!first.value || !first.validity.valid) return '';
        const offset = frequency.value === 'twice_week'
            ? 7 * Math.floor(index / 2) + 3 * (index % 2)
            : index * ({daily:1, alternate:2, weekly:7}[frequency.value]);
        const date = new Date(first.value + 'T00:00:00Z');
        date.setUTCDate(date.getUTCDate() + offset);
        return date.toISOString().slice(0,10);
    }

    function render() {
        slots.replaceChildren();
        if (!count.checkValidity() || !count.value) return;
        for (let i = 0; i < Number(count.value); i++) {
            const row = document.createElement('div');
            row.className = 'row g-2 align-items-center border-bottom pb-2';
            row.innerHTML = `<div class="col-1 text-muted small">${i + 1}</div>
                <div class="col-6 col-sm-4"><input type="date" class="form-control form-control-sm" aria-label="Session ${i+1} date" required></div>
                <div class="col-5 col-sm-3"><input type="time" class="form-control form-control-sm" step="900" aria-label="Session ${i+1} start" required></div>
                <output class="col-12 col-sm-4 small text-muted"></output>`;
            const [date, time] = row.querySelectorAll('input');
            const saved = records[i];
            date.value = saved?.date || day(i);
            time.value = saved?.locked ? saved.start : saved?.start || start.value;
            date.disabled = time.disabled = Boolean(saved?.locked);
            slots.append(row);
        }
    }

    function plan() {
        const rows = [...slots.children].map((row, i) => {
            const [date, time] = row.querySelectorAll('input');
            return records[i]?.locked ? records[i] : {date: date.value, start: time.value};
        });
        return {start:start.value, date:first.value, duration:Number(duration.value), frequency:frequency.value,
            rows, confirmed:confirm.checked};
    }

    function valid() {
        return [first, start, count, duration, ...slots.querySelectorAll('input')].every(field => field.checkValidity());
    }

    async function check() {
        clearTimeout(timer);
        if (!valid() || !byId('therapySelect').value) return false;
        const request = ++version;
        const data = new FormData();
        data.set('csrfmiddlewaretoken', document.querySelector('#visitForm [name=csrfmiddlewaretoken]').value);
        const plans = [{...plan(), id:currentRow ? read(currentRow, 'item_id') : '', name:byId('therapySearchInput').value}];
        document.querySelectorAll('#therapyList .therapy-prescription-row').forEach(row => {
            const value = read(row, 'schedule');
            if (row !== currentRow && value) {
                const other = JSON.parse(value);
                plans.push({...other, id:read(row,'item_id'), date:read(row,'start'),
                    frequency:read(row,'frequency'), name:row.querySelector('[title="Edit therapy"]').textContent.trim()});
            }
        });
        data.set('check_schedule', JSON.stringify(plans));
        try {
            const response = await fetch(location.pathname, {method:'POST', body:data, mode:'same-origin'});
            const result = await response.json();
            if (request !== version) return false;
            if (!response.ok) throw Error(result.error || 'Check the schedule.');
            const issues = result.warnings[0];
            warning.textContent = issues.join(' ');
            warning.hidden = override.hidden = !issues.length;
            return !issues.length || confirm.checked;
        } catch (error) {
            if (request === version) {
                warning.textContent = 'Unable to check the schedule. Review the dates and try again.';
                warning.hidden = false;
                override.hidden = true;
            }
            return false;
        }
    }

    function refresh() {
        version++;
        clearTimeout(timer);
        confirm.checked = false;
        override.hidden = warning.hidden = true;
        byId('courseRange').textContent = range(start.value, duration.value);
        [...slots.children].forEach((row, i) => {
            const slot = records[i];
            row.querySelector('output').textContent = slot?.locked
                ? [slot.label, slot.status].filter(Boolean).join(' · ')
                : range(row.querySelector('[type=time]').value, duration.value);
        });
        timer = setTimeout(check, 250);
    }

    function load(option, row = null) {
        currentRow = row;
        const saved = row && read(row,'schedule') ? JSON.parse(read(row,'schedule')) : null;
        start.value = saved?.start || defaultTime;
        duration.value = saved?.duration || option.dataset.duration || 45;
        if (!first.value) first.value = byId('therapyModal').dataset.visitDate;
        records = saved?.rows || [];
        if (row && !saved) {
            const past = JSON.parse(row.dataset.recorded || '[]');
            for (const record of past) records[record.number - 1] = record;
        }
        render();
        refresh();
    }

    for (const field of [first, frequency, start, count]) {
        field.addEventListener('input', () => {
            if (field !== count) records = records.map((r, i) => r?.locked ? r : {
                date: field === start ? r?.date : day(i), start: field === start ? start.value : r?.start
            });
            render();
            refresh();
        });
    }
    slots.addEventListener('input', () => { records = plan().rows; refresh(); });
    duration.addEventListener('input', refresh);
    byId('therapyModal').addEventListener('hidden.bs.modal', () => {
        clearTimeout(timer);
        version++;
        records = [];
        slots.replaceChildren();
        currentRow = null;
        confirm.checked = false;
        warning.hidden = override.hidden = true;
        byId('courseRange').textContent = '';
        duration.value = '';
        start.value = defaultTime;
    });
    start.value = defaultTime;

    function display(row) {
        const raw = read(row, 'schedule');
        if (!raw) return;
        const saved = JSON.parse(raw);
        const freq = row.querySelector('[name="therapy_frequency[]"]');
        const label = freq.selectedOptions[0].textContent + ' · ' + range(saved.start, saved.duration);
        row.querySelector('.course-time')?.remove();
        for (const [key, text] of [['sessions', read(row,'sessions')], ['frequency', label], ['start',read(row,'start')]]) {
            const field = row.querySelector('[name="therapy_' + key + '[]"]');
            field.hidden = true;
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'btn btn-sm text-start text-muted p-0';
            button.title = 'Edit schedule';
            button.textContent = text;
            button.onclick = () => editTherapy(button);
            field.after(button);
        }
    }
    document.querySelectorAll('#therapyList .therapy-prescription-row').forEach(display);
    return {load, check, plan, display};
})();
