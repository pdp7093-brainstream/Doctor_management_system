(() => {
    const byId = id => document.getElementById(id);
    const bill = byId('billForm');
    const dialog = byId('paymentDialog');
    const modal = bootstrap.Modal.getOrCreateInstance(dialog);
    const receipt = byId('receiptForm');
    const error = byId('collectionError');
    const submit = byId('paymentSubmit');
    const back = byId('paymentBack');
    const cash = byId('cashReceived');
    const ref = byId('paymentRef');
    const method = () => receipt.querySelector('[name=payment_method]:checked')?.value;
    let review, pending, confirming, saving = false;

    async function request(action, data, signal) {
        data.set('action', action);
        const response = await fetch(bill.action, {
            method: 'POST', body: data, signal,
            headers: {'X-Requested-With': 'XMLHttpRequest'}
        });
        if (!response.headers.get('content-type')?.includes('application/json')) {
            throw new Error('Reload the bill to check its payment status.');
        }
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Reload the bill and try again.');
        return result;
    }

    function change() {
        const difference = Math.round(cash.valueAsNumber * 100) - Math.round(Number(review.amount) * 100);
        byId('cashChange').textContent = !Number.isFinite(difference) || difference < 0
            ? '—' : '₹' + (difference / 100).toFixed(2);
    }

    function selectMethod() {
        const upi = method() === 'upi';
        cash.disabled = byId('cashFields').hidden = method() !== 'cash';
        byId('upiFields').hidden = !upi;
        byId('upiReady').hidden = !review.qr;
        byId('upiMissing').hidden = Boolean(review.qr);
        ref.disabled = !upi || !review.qr;
        submit.disabled = !method() || (upi && !review.qr);
        error.textContent = '';
        change();
    }

    function confirmStep(active) {
        confirming = active;
        byId('paymentChoices').hidden = active;
        byId('confirmReceipt').hidden = !active;
        back.textContent = active ? 'Back' : 'Cancel';
        submit.textContent = active ? 'Confirm Payment' : 'Payment Received';
        if (active) {
            byId('confirmationText').textContent =
                'Received ₹' + review.amount + ' by ' + (method() === 'cash' ? 'Cash' : 'UPI') + '?';
            back.focus();
        }
    }

    bill.addEventListener('submit', async event => {
        event.preventDefault();
        if (saving || dialog.classList.contains('show')) return;
        receipt.reset();
        pending?.abort();
        pending = new AbortController();
        const { signal } = pending;
        confirmStep(false);
        error.textContent = '';
        byId('paymentChoices').hidden = true;
        byId('paymentLoading').hidden = false;
        byId('collectionTotal').textContent = byId('summaryTotal').textContent;
        submit.disabled = true;
        modal.show();
        try {
            const result = await request('review', new FormData(bill), signal);
            if (signal.aborted) return;
            review = result;
            cash.min = review.amount;
            byId('collectionTotal').textContent = byId('upiAmount').textContent = '₹' + review.amount;
            const image = byId('collectionQR');
            if (review.qr) image.src = review.qr;
            else image.removeAttribute('src');
            byId('collectionUPI').textContent = review.upi_id;
            byId('paymentChoices').hidden = false;
            selectMethod();
        } catch (err) {
            if (!signal.aborted) error.textContent = err.message;
        } finally {
            if (!signal.aborted) byId('paymentLoading').hidden = true;
        }
    });

    dialog.addEventListener('hide.bs.modal', event => {
        if (saving) event.preventDefault();
        else pending?.abort();
    });
    dialog.addEventListener('hidden.bs.modal', () => byId('collectPayment').focus());
    receipt.querySelectorAll('[name=payment_method]').forEach(input => input.addEventListener('change', selectMethod));
    cash.addEventListener('input', change);
    back.addEventListener('click', () => confirming ? confirmStep(false) : modal.hide());

    receipt.addEventListener('submit', async event => {
        event.preventDefault();
        if (saving || submit.disabled) return;
        if (!confirming) return confirmStep(true);
        saving = true;
        back.disabled = submit.disabled = true;
        submit.textContent = 'Saving…';
        error.textContent = '';
        const data = new FormData(receipt);
        data.set('quote', review.quote);
        for (const key of ['bill_id', 'csrfmiddlewaretoken', 'notes']) {
            if (bill.elements[key]) data.set(key, bill.elements[key].value);
        }
        try {
            const result = await request('collect', data);
            window.location.assign(result.url);
        } catch (err) {
            saving = false;
            back.disabled = submit.disabled = false;
            confirmStep(false);
            error.textContent = err.message;
        }
    });
})();
