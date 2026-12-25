(() => {
    const form = document.getElementById('medicineEntry');
    const fields = form.elements;
    const stock = document.getElementById('stockPreview');
    const profit = document.getElementById('profitPreview');
    const format = new Intl.NumberFormat('en-IN', {maximumFractionDigits: 6});
    const money = new Intl.NumberFormat('en-IN', {maximumFractionDigits: 2});
    const examples = {ml: 200, tab: 10, cap: 15, g: 100, drop: 20};

    function update() {
        const pack = fields.unit.selectedOptions[0]?.text.toLowerCase() || 'pack';
        const packs = pack === 'box' ? 'boxes' : pack + 's';
        form.querySelectorAll('[data-pack]').forEach(node => node.textContent = pack);
        form.querySelectorAll('[data-packs]').forEach(node => node.textContent = packs);
        const size = fields.pack_size.valueAsNumber;
        const count = fields.stock.valueAsNumber;
        const unit = fields.pack_unit.value;
        fields.pack_size.placeholder = 'e.g. ' + (examples[unit] || 200);
        stock.hidden = !(Number.isInteger(count) && count >= 0 && size > 0 && unit);
        stock.textContent = stock.hidden ? '' :
            `${format.format(count)} ${count === 1 ? pack : packs} × ${format.format(size)} ${unit} = ${format.format(count * size)} ${unit} in stock`;

        const buy = fields.cost_price.valueAsNumber;
        const sell = fields.selling_price.valueAsNumber;
        profit.hidden = !(buy >= 0 && sell >= 0);
        profit.textContent = profit.hidden ? '' : `Profit per ${pack}: ₹${money.format(sell - buy)}`;
    }
    form.addEventListener('input', update);
    form.addEventListener('change', update);
    update();
    form.querySelector('[aria-invalid=true]')?.focus();
})();
