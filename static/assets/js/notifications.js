(() => {
    const center = document.querySelector('.notification-center');
    if (!center) return;
    const bell = document.getElementById('bellBtn');
    const badge = document.getElementById('bellBadge');
    const menu = document.getElementById('bellDropdown');
    const list = document.getElementById('bellAlertList');
    const inbox = document.getElementById('noticeInbox');
    const title = document.title;
    const icons = {
        appointment_request: 'calendar-plus',
        patient_cancelled: 'calendar-x',
        low_stock: 'exclamation-triangle',
        out_of_stock: 'exclamation-octagon',
        staff_created: 'person-plus'
    };
    let generation = 0;

    function relativeTime(timestamp) {
        const minutes = Math.floor((Date.now() - Date.parse(timestamp)) / 60000);
        if (minutes < 1) return 'Just now';
        if (minutes < 60) return minutes + ' min ago';
        if (minutes < 1440) return Math.floor(minutes / 60) + ' hr ago';
        const days = Math.floor(minutes / 1440);
        return days + (days === 1 ? ' day ago' : ' days ago');
    }

    function toggle(open) {
        menu.hidden = !open;
        bell.setAttribute('aria-expanded', String(open));
    }

    async function post(url) {
        const response = await fetch(url, {
            method: 'POST',
            headers: {'X-CSRFToken': center.querySelector('[name=csrfmiddlewaretoken]').value}
        });
        if (!response.ok || response.redirected) throw new Error('Notification update failed');
        return response.json();
    }

    function icon(row, kind) {
        row.querySelector('i').classList.add('bi-' + icons[kind]);
        row.dataset.kind = kind;
    }

    function updateCount(count) {
        badge.textContent = count;
        badge.hidden = !count;
        bell.setAttribute('aria-label', 'Notifications, ' + count + ' unread');
        document.title = count ? '(' + count + ') ' + title : title;
    }

    function showHandled(row, label) {
        if (!label || row.querySelector('.notice-handled')) return;
        row.classList.add('opacity-75');
        const chip = document.createElement('span');
        chip.className = 'notice-handled badge rounded-pill text-bg-light text-wrap text-start';
        chip.textContent = label;
        row.querySelector('.notice-copy').append(chip);
    }

    async function refresh() {
        if (document.hidden) return;
        const current = ++generation;
        try {
            const response = await fetch(center.dataset.feed, {cache: 'no-store'});
            if (response.redirected || !response.ok) return;
            const {unread_count: count, items} = await response.json();
            if (generation !== current) return;
            updateCount(count);
            const rows = items.map(item => {
                const row = document.getElementById('bellItem').content.firstElementChild.cloneNode(true);
                icon(row, item.kind);
                row.dataset.read = item.read_url;
                row.querySelector('strong').textContent = item.title;
                row.querySelector('.notice-copy span').textContent = item.body;
                row.querySelector('time').textContent = relativeTime(item.created_at);
                row.querySelector('.notice-dot').hidden = !item.unread;
                showHandled(row, item.handled);
                return row;
            });
            list.replaceChildren(...rows);
            if (!rows.length) list.textContent = 'No notifications';
        } catch {
            if (!list.children.length) list.textContent = 'Unable to load notifications';
        }
    }

    document.querySelectorAll('.notice-list .notice-row').forEach(row => icon(row, row.dataset.kind));
    bell.addEventListener('click', () => toggle(menu.hidden));
    document.addEventListener('keydown', e => {
        if (e.key === 'Escape' && !menu.hidden) {
            toggle(false);
            bell.focus();
        }
    });
    document.addEventListener('click', async e => {
        if (!center.contains(e.target)) toggle(false);
        const button = e.target.closest('[data-read], [data-mark-all], [data-clear-all]');
        if (!button) return;
        const {read, markAll, clearAll} = button.dataset;
        button.disabled = true;
        try {
            const result = await post(read || markAll || clearAll);
            if (read) {
                ++generation;
                updateCount(result.unread_count);
                button.querySelector('.notice-dot')?.remove();
                showHandled(button, result.handled);
            }
            if (read && center.contains(button)) {
                location.assign(result.url);
                return;
            }
            if (clearAll || (markAll && inbox)) {
                location.reload();
                return;
            }
            if (read) {
                const detail = document.getElementById('noticeDetail');
                inbox.querySelectorAll('[aria-pressed]').forEach(row => row.setAttribute('aria-pressed', String(row === button)));
                detail.innerHTML = result.detail;
                detail.focus({preventScroll: true});
                detail.scrollIntoView({block: 'nearest'});
            }
            refresh();
        } catch {
            window.Swal.fire('Unable to update notifications', 'Refresh the page and try again.', 'error');
        } finally {
            button.disabled = false;
        }
    });
    let timer;
    function poll() {
        clearInterval(timer);
        if (!document.hidden) {
            refresh();
            timer = setInterval(refresh, 30000);
        }
    }
    document.addEventListener('visibilitychange', poll);
    poll();
})();
