(() => {
    const form = document.querySelector('.therapy-form');
    if (!form) return;
    const {
        name,
        description,
        duration_minutes: duration,
        default_sessions: sessions,
        session_price: price,
        package_price: packagePrice,
        is_active: isActive,
        sort_order: sortOrder,
    } = form.elements;
    const fields = document.getElementById('package-fields');
    const total = document.getElementById('therapy-total');
    const zeroNote = document.getElementById('therapyZeroNote');
    const previewCard = document.getElementById('therapyPreviewCard');
    const previewName = document.getElementById('previewTherapyName');
    const previewDesc = document.getElementById('previewTherapyDesc');
    const previewDuration = document.getElementById('previewTherapyDuration');
    const previewPrice = document.getElementById('previewTherapyPrice');
    const previewBadge = document.getElementById('previewTherapyBadge');
    const dirtyBadge = document.getElementById('therapyDirtyBadge');
    const rupees = new Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR', minimumFractionDigits: 0, maximumFractionDigits: 2});

    function snapshot() {
        return JSON.stringify({
            name: name.value,
            description: description ? description.value : '',
            duration: duration ? duration.value : '',
            sessions: sessions.value,
            billing: form.elements.default_billing_type.value,
            price: price.value,
            packagePrice: packagePrice ? packagePrice.value : '',
            isActive: isActive ? isActive.checked : true,
            sortOrder: sortOrder ? sortOrder.value : '0',
        });
    }

    const initialSnapshot = snapshot();

    function update() {
        const packaged = form.elements.default_billing_type.value === 'package';
        fields.hidden = fields.disabled = !packaged;
        name.setCustomValidity(name.value.trim() ? '' : 'Enter a therapy name.');

        const count = sessions.valueAsNumber || 1;
        const label = count + (count === 1 ? ' session' : ' sessions');
        total.textContent = '';

        const pkgVal = packagePrice && packagePrice.value !== '' ? packagePrice.valueAsNumber : 0;
        const sessVal = price && price.value !== '' ? price.valueAsNumber : 0;

        if (sessions.validity.valid) {
            if (packaged) {
                total.textContent = packagePrice.value && packagePrice.validity.valid
                    ? `Package ${rupees.format(pkgVal)} · ${label}`
                    : `Package · ${label}`;
            } else if (price.validity.valid) {
                total.textContent = `${label} × ${rupees.format(sessVal)} = ${rupees.format(count * sessVal)}`;
            }
        }

        if (zeroNote) {
            const activeAmount = packaged ? pkgVal : sessVal;
            zeroNote.hidden = Number.isNaN(activeAmount) || activeAmount > 0;
        }

        if (previewCard) {
            if (previewName) {
                previewName.textContent = name.value.trim() || 'Therapy Name';
            }
            if (previewDesc && description) {
                previewDesc.textContent = description.value.trim() || 'Short note for staff will appear here.';
            }
            if (previewDuration && duration) {
                const mins = duration.value !== '' ? duration.value : '0';
                previewDuration.textContent = `${mins} min`;
            }
            if (previewPrice) {
                if (packaged) {
                    const amt = Number.isNaN(pkgVal) ? 0 : pkgVal;
                    previewPrice.textContent = `${rupees.format(amt)} package of ${count}`;
                } else {
                    const amt = Number.isNaN(sessVal) ? 0 : sessVal;
                    previewPrice.textContent = `${rupees.format(amt)} / session`;
                }
            }
            if (previewBadge && isActive) {
                const active = isActive.checked;
                previewBadge.textContent = active ? 'Active' : 'Hidden';
                previewBadge.classList.toggle('is-active', active);
                previewBadge.classList.toggle('is-hidden', !active);
            }
        }

        if (dirtyBadge) {
            dirtyBadge.hidden = snapshot() === initialSnapshot;
        }
    }

    form.addEventListener('input', update);
    form.addEventListener('change', update);
    form.addEventListener('invalid', () => form.classList.add('was-validated'), true);
    window.addEventListener('pageshow', update);
    update();
})();
