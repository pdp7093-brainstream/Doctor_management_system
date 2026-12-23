(() => {
    const form = document.querySelector('.therapy-form');
    if (!form) return;
    const {name, default_sessions: sessions, session_price: price, package_price: packagePrice} = form.elements;
    const fields = document.getElementById('package-fields');
    const total = document.getElementById('therapy-total');
    const rupees = new Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR', minimumFractionDigits: 0});

    function update() {
        const packaged = form.elements.default_billing_type.value === 'package';
        fields.hidden = fields.disabled = !packaged;
        name.setCustomValidity(name.value.trim() ? '' : 'Enter a therapy name.');
        const count = sessions.valueAsNumber;
        const label = count + (count === 1 ? ' session' : ' sessions');
        total.textContent = '';
        if (!sessions.validity.valid) return;
        if (packaged) {
            total.textContent = packagePrice.value && packagePrice.validity.valid
                ? `Package ${rupees.format(packagePrice.valueAsNumber)} · ${label}`
                : `Package · ${label}`;
        } else if (price.validity.valid) {
            const amount = price.valueAsNumber;
            total.textContent = `${label} × ${rupees.format(amount)} = ${rupees.format(count * amount)}`;
        }
    }

    form.addEventListener('input', update);
    form.addEventListener('invalid', () => form.classList.add('was-validated'), true);
    window.addEventListener('pageshow', update);
    update();
})();
