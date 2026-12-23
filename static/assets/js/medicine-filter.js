(() => {
    const form = document.getElementById('medicineFilterForm');
    const search = document.getElementById('searchInput');
    let searchTimer;

    search.addEventListener('input', () => {
        document.getElementById('medicineSearchParam').value = search.value;
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => {
            const params = new URLSearchParams(location.search);
            const value = search.value.trim();
            if (value) params.set('search', value);
            else params.delete('search');
            params.delete('page');
            location.search = params.toString();
        }, 350);
    });

    document.getElementById('filterResetBtn').addEventListener('click', () => {
        form.querySelectorAll('select').forEach(select => { select.value = ''; });
        form.requestSubmit();
    });

    const panel = document.getElementById('filterPanel');
    const trigger = document.getElementById('filterToggleBtn');
    const select = document.getElementById('filterType');
    const label = form.querySelector('label[for="filterType"]');
    const picker = document.getElementById('typePicker');
    const input = document.getElementById('typeSearch');
    const list = document.getElementById('typeOptions');
    const empty = document.getElementById('typeEmpty');
    const desktop = window.matchMedia('(min-width: 768px)');

    // The original select remains the only submitted type field, including on mobile.
    const options = Array.from(select.options, (option, index) => {
        const row = document.createElement('div');
        row.id = 'medicine-type-' + index;
        row.setAttribute('role', 'option');
        row.textContent = option.text;
        row.addEventListener('click', () => choose(row));
        list.append(row);
        return row;
    });
    let active;

    function highlight(row) {
        active?.classList.remove('type-highlight');
        active = row;
        if (!row) {
            input.removeAttribute('aria-activedescendant');
            return;
        }
        row.classList.add('type-highlight');
        input.setAttribute('aria-activedescendant', row.id);
        if (row.offsetTop < list.scrollTop || row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight) {
            list.scrollTop = row.offsetTop - list.clientHeight / 2;
        }
    }

    function closeList() {
        list.hidden = true;
        empty.hidden = true;
        input.setAttribute('aria-expanded', 'false');
        input.value = select.selectedOptions[0].text;
        highlight(null);
    }

    function showList(query = '') {
        const term = query.trim().toLowerCase();
        options.forEach((row, index) => {
            row.hidden = !row.textContent.toLowerCase().includes(term);
            row.setAttribute('aria-selected', String(index === select.selectedIndex));
        });
        list.hidden = false;
        input.setAttribute('aria-expanded', 'true');
        highlight(term ? options.find(row => !row.hidden) : options[select.selectedIndex]);
        empty.hidden = Boolean(active);
    }

    function choose(row) {
        select.selectedIndex = options.indexOf(row);
        closeList();
    }

    function syncPicker() {
        closeList();
        select.hidden = desktop.matches;
        picker.hidden = !desktop.matches;
        label.htmlFor = desktop.matches ? input.id : select.id;
    }

    desktop.addEventListener('change', syncPicker);
    select.addEventListener('change', closeList);
    syncPicker();

    input.addEventListener('click', () => {
        if (!list.hidden) return;
        input.value = '';
        showList();
    });
    input.addEventListener('input', () => showList(input.value));
    input.addEventListener('keydown', event => {
        if (event.key === 'Tab') return closeList();
        if (event.key === 'Escape' && !list.hidden) {
            event.stopPropagation();
            closeList();
            return;
        }
        if (event.key === 'Enter' && !list.hidden) {
            event.preventDefault();
            if (active) choose(active);
            return;
        }
        if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
        event.preventDefault();
        if (list.hidden) {
            input.value = '';
            showList();
        }
        const visible = options.filter(row => !row.hidden);
        const next = visible.indexOf(active) + (event.key === 'ArrowDown' ? 1 : -1);
        if (visible[next]) highlight(visible[next]);
    });

    function closePanel() {
        closeList();
        panel.classList.add('d-none');
        trigger.setAttribute('aria-expanded', 'false');
    }

    trigger.addEventListener('click', () => {
        clearTimeout(searchTimer);
        if (!panel.classList.contains('d-none')) return;
        syncPicker();
        panel.classList.remove('d-none');
        trigger.setAttribute('aria-expanded', 'true');
    });
    for (const name of ['click', 'mouseup']) {
        panel.addEventListener(name, event => event.stopPropagation());
    }
    document.getElementById('closeFilterPanel').addEventListener('click', closePanel);
    document.addEventListener('pointerdown', event => {
        if (panel.classList.contains('d-none') || trigger.contains(event.target)) return;
        if (!panel.contains(event.target)) closePanel();
        else if (!picker.contains(event.target) && !list.hidden) closeList();
    }, true);
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !panel.classList.contains('d-none')) closePanel();
    });
})();
