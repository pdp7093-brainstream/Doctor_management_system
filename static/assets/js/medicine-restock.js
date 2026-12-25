(() => {
    const root = document.getElementById('restockModal');
    const dialog = root.querySelector('.modal-dialog');
    const modal = bootstrap.Modal.getOrCreateInstance(root);
    const url = new URL(location.href);
    let loading;
    let saving = false;
    let trigger;

    function showError(message) {
        if (window.Swal) Swal.fire({icon: 'error', title: message});
        else window.alert(message);
    }

    function previewReceipt() {
        const result = dialog.querySelector('[data-current]');
        if (!result) return;
        const received = dialog.querySelector('[name=quantity]').valueAsNumber;
        const total = Number(result.dataset.current) + received;
        result.hidden = !Number.isInteger(received) || received < 1 || total > 2147483647;
        result.textContent = result.hidden ? '' :
            `New total: ${total.toLocaleString('en-IN')} ${total === 1 ? result.dataset.one : result.dataset.many}`;
    }
    root.addEventListener('input', previewReceipt);

    async function openRestock(id, button) {
        if (!/^[1-9]\d{0,17}$/.test(id)) return showError('Medicine not found');
        loading?.abort();
        loading = new AbortController();
        const {signal} = loading;
        trigger = button;
        try {
            const endpoint = root.dataset.endpoint.replace(/0\/$/, id + '/');
            const response = await fetch(endpoint, {signal, cache: 'no-store', redirect: 'error'});
            if (!response.ok) throw new Error();
            const html = await response.text();
            if (signal.aborted) return;
            dialog.innerHTML = html;
            modal.show();
        } catch {
            if (!signal.aborted) showError('Unable to load this medicine');
        }
    }

    root.addEventListener('shown.bs.modal', () => dialog.querySelector('[name=quantity]').focus());
    root.addEventListener('hide.bs.modal', event => {
        if (saving) event.preventDefault();
    });
    root.addEventListener('hidden.bs.modal', () => {
        dialog.replaceChildren();
        trigger?.focus();
    });
    root.addEventListener('submit', async event => {
        event.preventDefault();
        if (saving) return;
        const form = event.target;
        const button = form.querySelector('[type=submit]');
        saving = button.disabled = true;
        try {
            const response = await fetch(form.action, {
                method: 'POST', body: new FormData(form), redirect: 'error',
                headers: {'X-Requested-With': 'XMLHttpRequest'}
            });
            if (response.status === 400) {
                dialog.innerHTML = await response.text();
                previewReceipt();
                dialog.querySelector('[aria-invalid=true]')?.focus();
                return;
            }
            if (!response.ok || !(await response.json()).success) throw new Error();
            location.reload();
        } catch {
            form.querySelector('[role=alert]').textContent = 'Could not verify receipt. Refresh to check stock before retrying.';
        } finally {
            saving = false;
        }
    });
    document.querySelectorAll('[data-restock]').forEach(button => {
        button.addEventListener('click', event => {
            event.stopPropagation();
            openRestock(button.dataset.restock, button);
        });
    });
    if (url.searchParams.has('restock')) {
        const id = url.searchParams.get('restock');
        url.searchParams.delete('restock');
        history.replaceState(history.state, '', url);
        openRestock(id);
    }
})();
