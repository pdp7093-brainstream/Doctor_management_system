(() => {
    document.addEventListener('submit', async event => {
        const form = event.target;
        if (!form.matches('[data-detail-actions]')) return;
        event.preventDefault();
        const button = event.submitter;
        if (!button || !button.hasAttribute('formaction') || form.dataset.busy) return;
        const box = form.querySelector('[data-reason]');
        const input = box.querySelector('input');
        const error = form.querySelector('[role="alert"]');
        const minimum = Number(button.dataset.min);
        if (minimum && input.disabled) {
            box.hidden = input.disabled = false;
            box.querySelector('label').textContent = button.textContent + ' reason';
            button.textContent = 'Confirm ' + button.textContent.toLowerCase();
            form.querySelectorAll('.btn-success').forEach(item => item.hidden = true);
            input.focus();
            return;
        }
        if (minimum && input.value.trim().length < minimum) {
            error.textContent = minimum === 1 ? 'Enter a reason.' : 'Enter at least 5 characters.';
            error.hidden = false;
            input.focus();
            return;
        }
        form.dataset.busy = 'true';
        button.disabled = true;
        try {
            const response = await fetch(button.formAction, {
                method: 'POST',
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                body: new URLSearchParams(new FormData(form)),
                redirect: 'error',
            });
            const result = await response.json();
            if (!response.ok || !result.success) {
                error.textContent = result.error || 'Unable to update appointment.';
                error.hidden = false;
                return;
            }
            window.location.reload();
        } catch {
            error.textContent = 'Could not verify the update. Refresh to check the appointment.';
            error.hidden = false;
        } finally {
            delete form.dataset.busy;
            button.disabled = false;
        }
    });

    const dialog = document.getElementById('appointmentDetailDialog');
    if (!dialog || !window.bootstrap?.Modal) return;

    const modal = bootstrap.Modal.getOrCreateInstance(dialog);
    const body = dialog.querySelector('.ad-panel');
    let trigger;
    let pending;

    dialog.addEventListener('hidden.bs.modal', () => {
        pending?.abort();
        body.replaceChildren();
        trigger?.focus();
    });

    document.addEventListener('click', event => {
        const link = event.target.closest('a[data-appointment-detail]');
        if (!link || event.defaultPrevented || event.button !== 0 ||
            event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;

        event.preventDefault();
        showAppointment(link.href, link);
    });

    function notFound() {
        const toast = document.createElement('div');
        toast.className = 'toast position-fixed top-0 end-0 m-3 p-3 text-bg-dark';
        toast.setAttribute('role', 'alert');
        toast.textContent = 'Appointment not found';
        document.body.append(toast);
        toast.addEventListener('hidden.bs.toast', () => toast.remove());
        bootstrap.Toast.getOrCreateInstance(toast).show();
    }

    async function showAppointment(url, link) {
        trigger = link;
        pending?.abort();
        pending = new AbortController();
        const { signal } = pending;
        const message = document.createElement('div');
        message.className = 'ad-header';
        const close = document.createElement('button');
        close.className = 'btn-close ms-auto';
        close.dataset.bsDismiss = 'modal';
        close.setAttribute('aria-label', 'Close');
        message.append('Loading appointment…', close);
        body.replaceChildren(message);
        modal.show(link);
        try {
            const response = await fetch(url, {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                signal,
                redirect: 'error',
            });
            if (response.status === 404 && !signal.aborted) {
                modal.hide();
                notFound();
                return;
            }
            if (!response.ok) throw new Error('Appointment unavailable');
            const html = await response.text();
            if (!signal.aborted) body.innerHTML = html;
        } catch {
            if (signal.aborted) return;
            const fallback = document.createElement('a');
            fallback.href = url;
            fallback.textContent = 'Open appointment page';
            message.replaceChildren('Could not load appointment. ', fallback, close);
        }
    }

    const page = new URL(location.href);
    const hid = page.searchParams.get('open');
    if (hid !== null && document.getElementById('appointmentStatus')) {
        page.searchParams.delete('open');
        page.searchParams.set('status', 'all');
        history.replaceState(history.state, '', page);
        if (/^[a-zA-Z0-9]{1,11}$/.test(hid)) {
            showAppointment(dialog.dataset.detailUrl.replace('HID', hid));
        } else {
            notFound();
        }
    }
})();
