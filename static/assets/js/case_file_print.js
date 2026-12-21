(() => {
    const form = document.querySelector('.cf-print-tools');
    const button = form.querySelector('button');
    const status = form.querySelector('output');
    document.getElementById('cfPaper').addEventListener('change', event => {
        document.body.classList.toggle('cf-paper', event.target.checked);
    });

    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (button.disabled) return;
        button.disabled = true;
        status.textContent = '';
        try {
            const response = await fetch(form.action, {method: 'POST', body: new FormData(form)});
            if (!response.ok) throw new Error();
            const result = await response.json();
            if ('BroadcastChannel' in window) {
                const channel = new BroadcastChannel('case-file-' + form.dataset.patient);
                channel.postMessage(result);
                channel.close();
            }
            window.print();
        } catch {
            status.textContent = 'Could not record this print. Please retry.';
        } finally {
            button.disabled = false;
        }
    });

    window.addEventListener('load', async () => {
        await document.fonts.ready;
        for (const body of document.querySelectorAll('.cf-a4-body')) {
            const last = body.lastElementChild;
            if (last && last.getBoundingClientRect().bottom > body.getBoundingClientRect().bottom) {
                status.textContent = 'A page no longer fits. Move a visit to another page in the builder before printing.';
                return;
            }
        }
        button.disabled = false;
        if (form.hasAttribute('data-auto-print')) form.requestSubmit();
    });
})();
