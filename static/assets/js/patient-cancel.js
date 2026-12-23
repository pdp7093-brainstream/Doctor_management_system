(() => {
    const dialog = document.getElementById('patientCancelDialog');
    const form = dialog.querySelector('form');
    const reason = form.elements.cancellation_reason;
    const error = form.querySelector('[role="alert"]');
    let pending = false;

    // Filter and pagination requests replace dashboard rows.
    document.addEventListener('click', event => {
        const button = event.target.closest('[data-cancel-url]');
        if (!button) return;
        form.reset();
        form.action = button.dataset.cancelUrl;
        error.textContent = '';
        dialog.querySelector('#cancelSlot').textContent = button.dataset.slot;
        dialog.querySelector('#otherReason').hidden = true;
        dialog.showModal();
    });
    reason.addEventListener('change', () => {
        dialog.querySelector('#otherReason').hidden = reason.value !== 'Other';
    });
    dialog.addEventListener('click', event => {
        if (!pending && event.target.closest('[data-close]')) dialog.close();
    });
    dialog.addEventListener('cancel', event => {
        if (pending) event.preventDefault();
    });
    dialog.addEventListener('close', () => {
        if (form.hidden) window.location.reload();
    });
    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (pending) return;
        pending = true;
        error.textContent = '';
        const buttons = form.querySelectorAll('button');
        buttons.forEach(button => button.disabled = true);
        try {
            const response = await fetch(form.action, {method: 'POST', body: new FormData(form)});
            const result = await response.json();
            if (!response.ok || !result.success) {
                error.textContent = result.error || 'Unable to cancel this appointment.';
                return;
            }
            form.hidden = true;
            dialog.querySelector('#cancelTitle').textContent = 'Appointment cancelled successfully.';
            const done = dialog.querySelector(':scope > [data-close]');
            done.hidden = false;
            done.focus();
        } catch {
            error.textContent = 'Could not confirm cancellation. Refresh the page to check your appointment.';
        } finally {
            pending = false;
            buttons.forEach(button => button.disabled = false);
        }
    });
})();
