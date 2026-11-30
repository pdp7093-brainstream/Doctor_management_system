(function () {
    const container = document.getElementById('variantsContainer');
    const form = document.querySelector('.patient-form-grid');
    if (!container || !form) return;

    const byName = selector => form.querySelector(selector);
    const text = (selector, value) => {
        const node = document.querySelector(selector);
        if (node) node.textContent = value;
    };

    function ensureHint(input, className) {
        let hint = input.parentElement.querySelector('.' + className);
        if (!hint) {
            hint = document.createElement('small');
            hint.className = className;
            input.insertAdjacentElement('afterend', hint);
        }
        return hint;
    }

    function updateVariant(row) {
        const power = row.querySelector('[name="power[]"]')?.value.trim() || 'Pack size';
        const cost = Number(row.querySelector('[name="cost_price[]"]')?.value || 0);
        const selling = Number(row.querySelector('[name="selling_price[]"]')?.value || 0);
        const packsValue = row.querySelector('[name="total_strips[]"]')?.value;
        const upsValue = row.querySelector('[name="unit_per_strip[]"]')?.value;
        const packs = Number(packsValue || 0);
        const units = Number(upsValue || 0);
        const unitSelect = row.querySelector('[name="unit[]"]');
        const unit = unitSelect?.selectedOptions[0]?.textContent.trim() || 'units';
        const stockText = upsValue && packsValue !== ''
            ? `${packs} × ${units} = ${packs * units} ${unit}`
            : `${packsValue === '' ? 0 : packs} packs`;
        const free = row.querySelector('.free-sample-checkbox')?.checked;
        let margin = '';
        if (free) margin = '<span class="medicine-margin free">Free</span>';
        else if (cost > 0 && selling > 0) {
            const percent = ((selling - cost) / cost) * 100;
            margin = percent >= 0
                ? `<span class="medicine-margin good">Margin ${percent.toFixed(1)}%</span>`
                : '<span class="medicine-margin bad">Below cost</span>';
        }
        const summary = document.createElement('div');
        summary.className = 'medicine-summary-variant';
        const line = document.createElement('div');
        line.textContent = `${power} · ₹${selling || 0} · ${stockText}`;
        summary.appendChild(line);
        if (margin) summary.insertAdjacentHTML('beforeend', margin);
        row._medicineSummary = summary;

        const totalHint = ensureHint(row.querySelector('[name="unit_per_strip[]"]'), 'medicine-live-total');
        totalHint.textContent = packsValue !== '' && upsValue ? `Total: ${packs * units} ${unit}` : '';

        const mfg = row.querySelector('[name="mfg_date[]"]');
        const exp = row.querySelector('[name="exp_date[]"]');
        if (mfg && exp) {
            const dateHint = ensureHint(exp, 'medicine-date-hint');
            dateHint.classList.remove('error', 'soon');
            dateHint.textContent = '';
            if (mfg.value && exp.value && exp.value < mfg.value) {
                dateHint.classList.add('error');
                dateHint.textContent = 'Expiry is before manufacturing date';
            } else if (exp.value) {
                const expiry = new Date(`${exp.value}T00:00:00`);
                const today = new Date(); today.setHours(0, 0, 0, 0);
                const days = (expiry - today) / 86400000;
                if (days >= 0 && days <= 90) {
                    dateHint.classList.add('soon');
                    dateHint.textContent = 'Expiring soon';
                }
            }
        }
    }

    function render() {
        const name = byName('[name="name"]')?.value.trim();
        text('#summaryMedicineName', name || 'New medicine');
        text('#summaryShortName', byName('[name="short_name"]')?.value.trim() || '');
        const typeLabel = document.querySelector('.med-type-label')?.textContent.trim();
        text('#summaryMedicineType', typeLabel && typeLabel !== 'Select medicine type' ? typeLabel : 'Type not selected');
        text('#summaryCompany', byName('[name="company"]')?.value.trim() || 'Company not set');
        const summaryList = document.getElementById('medicineSummaryVariants');
        if (!summaryList) return;
        summaryList.replaceChildren();
        container.querySelectorAll('.variant-row').forEach(row => {
            updateVariant(row);
            if (row._medicineSummary) summaryList.appendChild(row._medicineSummary);
        });
    }

    form.addEventListener('input', render);
    form.addEventListener('change', render);
    new MutationObserver(render).observe(container, { childList: true });
    render();
})();
