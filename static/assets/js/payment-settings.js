(() => {
    const form = document.getElementById('paymentForm');
    const fields = form.elements;
    const image = document.getElementById('qrPreview');
    const status = document.getElementById('qrStatus');
    const empty = document.getElementById('qrEmpty');
    let timer, controller, objectUrl;

    function show(source, message) {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        objectUrl = source instanceof Blob ? URL.createObjectURL(source) : null;
        if (source) image.src = objectUrl || source;
        else image.removeAttribute('src');
        image.hidden = !source;
        empty.hidden = Boolean(source);
        status.textContent = message;
    }

    function fallback(message) {
        const file = fields.qr_image.files[0];
        const saved = fields['qr_image-clear']?.checked ? null : image.dataset.fallback;
        const source = file || saved;
        show(source, source ? 'Fallback QR image' : message);
    }

    function refresh() {
        clearTimeout(timer);
        controller?.abort();
        const id = fields.upi_id.value.trim();
        const name = fields.payee_name.value.trim();
        document.getElementById('payeePreview').textContent = name || 'Scan to pay';
        document.getElementById('upiPreview').textContent = id;
        fields.payee_name.required = Boolean(id);
        if (!fields.accept_upi.checked) return show(null, 'UPI payments are off.');
        if (!id || !name) return fallback('Enter a UPI ID and payee name to preview the code.');
        show(null, 'Generating QR code…');
        controller = new AbortController();
        const { signal } = controller;
        timer = setTimeout(async () => {
            try {
                const response = await fetch(form.action, {
                    method: 'POST', signal,
                    body: new URLSearchParams({
                        preview: '1', upi_id: id, payee_name: name,
                        csrfmiddlewaretoken: fields.csrfmiddlewaretoken.value
                    })
                });
                if (signal.aborted) return;
                if (response.status === 400) return fallback('Check the UPI ID and payee name.');
                if (!response.ok || !response.headers.get('Content-Type')?.startsWith('image/svg+xml')) {
                    throw new Error();
                }
                const svg = await response.blob();
                if (!signal.aborted) show(svg, 'Scan with any UPI app to pay.');
            } catch {
                if (!signal.aborted) fallback('QR preview unavailable.');
            }
        }, 250);
    }
    form.addEventListener('input', refresh);
    image.addEventListener('error', () => show(null, 'QR image unavailable.'));
    refresh();
})();
