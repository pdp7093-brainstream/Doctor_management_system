(() => {
    const dialog = document.getElementById('appointmentDetailDialog');
    if (!dialog || !window.bootstrap?.Modal) return;

    const modal = bootstrap.Modal.getOrCreateInstance(dialog);
    const body = dialog.querySelector('.modal-body');
    let trigger;
    let pending;

    dialog.addEventListener('hidden.bs.modal', () => {
        pending?.abort();
        body.replaceChildren();
        trigger?.focus();
    });

    document.addEventListener('click', async event => {
        const link = event.target.closest('a[data-appointment-detail]');
        if (!link || event.defaultPrevented || event.button !== 0 ||
            event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;

        event.preventDefault();
        trigger = link;
        pending?.abort();
        pending = new AbortController();
        const { signal } = pending;
        body.textContent = 'Loading appointment…';
        modal.show(link);
        try {
            const response = await fetch(link.href, {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                signal,
                redirect: 'error',
            });
            if (!response.ok) throw new Error('Appointment unavailable');
            const html = await response.text();
            if (!signal.aborted) body.innerHTML = html;
        } catch {
            if (signal.aborted) return;
            const fallback = document.createElement('a');
            fallback.href = link.href;
            fallback.textContent = 'Open appointment page';
            body.replaceChildren('Could not load appointment. ', fallback);
        }
    });
})();
