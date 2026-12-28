(() => {
    const byId = id => document.getElementById(id);
    const form = byId('billForm');
    const list = byId('purchaseItems');
    const modal = byId('quickMedicine');
    const quick = modal.querySelector('form');
    const money = new Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR'});
    const amount = paise => money.format(paise / 100);
    const number = value => Number(value.toFixed(6));
    const field = (row, key) => row.querySelector('[name="' + key + '[]"]');
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const threshold = new Date(today.getFullYear(), today.getMonth() + 6, 1);
    threshold.setDate(Math.min(today.getDate(), new Date(today.getFullYear(), today.getMonth() + 7, 0).getDate()));
    let pickNew;

    function totals() {
        let subtotal = 0, gst = 0;
        const rows = Array.from(list.children);
        rows.forEach((row, i) => {
            const value = name => field(row, name).value;
            const qty = +value('quantity_strips');
            const unit = value('bought_unit');
            const divisor = ['g', 'ml'].includes(unit) ? 1000 : 1;
            // Round the line in paise before applying its GST, as on the server.
            const net = Math.round(Math.round(qty * 10000) * Math.round(+value('strip_price') * 100) / (10000 * divisor));
            const tax = Math.round(net * Math.round(+value('tax_percent') * 100) / 10000);
            subtotal += net;
            gst += tax;
            row.querySelector('.purchase-item-index').textContent = 'Item ' + (i + 1);
            row.querySelector('.purchase-remove-btn').disabled = rows.length === 1;
            row.querySelector('.row-total').textContent = amount(net + tax);
            const med = row.medicine;
            const hint = row.querySelector('.conversion');
            hint.textContent = '';
            if (med && unit !== 'pack' && qty > 0) {
                const base = number(qty * 1000 / divisor);
                const packs = number(base / med.size);
                hint.textContent = (divisor === 1 ? qty + ' ' + unit + ' = ' : '') +
                    base + ' ' + med.unit + ' = ' + packs + ' ' + (packs === 1 ? med.pack : med.plural);
            }
            const expiry = field(row, 'expiry_date');
            const date = new Date(expiry.value + 'T00:00:00');
            expiry.setCustomValidity(expiry.value && expiry.value <= value('mfg_date') ? 'Expiry must be after manufacture.' : '');
            row.querySelector('.expiry-warning').textContent = date < today ? 'Already expired' :
                date < threshold ? 'Expires in less than 6 months' : '';
        });
        byId('itemCount').textContent = rows.length + (rows.length === 1 ? ' item' : ' items');
        byId('subtotal').textContent = amount(subtotal);
        byId('gst').textContent = amount(gst);
        byId('grandTotal').textContent = amount(subtotal + gst);
    }

    function addRow(initial = {}) {
        const row = byId('itemTemplate').content.firstElementChild.cloneNode(true);
        list.append(row);
        const find = selector => row.querySelector(selector);
        const input = key => field(row, key);
        const search = find('.search');
        const picker = find('.picker');
        const choices = find('.choices');
        const unit = input('bought_unit');
        const qty = input('quantity_strips');
        const price = input('strip_price');
        const packInfo = med => med.pack[0].toUpperCase() + med.pack.slice(1) +
            (med.size ? ' · ' + Number(med.size) + ' ' + med.unit + ' each' : '');

        function setMode(loose) {
            const med = row.medicine;
            const bulk = med?.unit === 'ml' ? 'L' : 'kg';
            const available = med?.size && ['g', 'ml'].includes(med.unit);
            find('.loose').disabled = !available;
            find('.loose').title = available ? '' : 'Choose a medicine packed in g or ml';
            for (const button of row.querySelectorAll('.leave-type-btn')) {
                const selected = button === find(loose ? '.loose' : '.packs');
                button.classList.toggle('active', selected);
                button.setAttribute('aria-pressed', selected);
            }
            unit.replaceChildren(...(loose ? [bulk, med.unit] : ['pack']).map(u => new Option(u, u)));
            unit.hidden = !loose;
            qty.step = qty.min = loose ? '0.0001' : '1';
            find('.quantity-label').textContent = loose ? 'Loose quantity' : 'How many ' + (med?.plural || 'packs') + '?';
            find('.price-label').textContent = 'Buying price per ' + (loose ? bulk : 'pack');
            price.value = med ? (loose ? med.bulk : med.price) : '';
            totals();
        }

        function select(med) {
            picker.hidden = true;
            row.medicine = med;
            input('variant_id').value = med?.id || '';
            search.setCustomValidity(med ? '' : 'Choose a medicine from the list.');
            if (med) search.value = med.name;
            find('.pack-info').textContent = med ? packInfo(med) : '';
            input('selling_price').value = '';
            input('selling_price').placeholder = med ? 'Keep ' + money.format(med.selling) : 'Optional';
            setMode(false);
        }

        let timer, request;
        function lookup() {
            clearTimeout(timer);
            request?.abort();
            picker.hidden = false;
            choices.replaceChildren();
            timer = setTimeout(async () => {
                request = new AbortController();
                try {
                    const response = await fetch(quick.action + '?q=' + encodeURIComponent(search.value), {signal: request.signal});
                    const {options} = await response.json();
                    for (const med of options) {
                        const button = document.createElement('button');
                        button.type = 'button';
                        button.className = 'list-group-item list-group-item-action small';
                        button.textContent = med.name + ' · ' + packInfo(med);
                        button.onclick = () => select(med);
                        choices.append(button);
                    }
                    if (!options.length) choices.textContent = 'No matching medicines';
                } catch (error) {
                    if (error.name !== 'AbortError') choices.textContent = 'Could not search. Please try again.';
                }
            }, 160);
        }
        search.oninput = () => { select(null); lookup(); };
        search.onfocus = lookup;
        search.onclick = () => { if (picker.hidden) lookup(); };
        search.onkeydown = event => {
            if (event.key === 'Escape') picker.hidden = true;
            if (event.key === 'Enter') {
                event.preventDefault();
                if (!picker.hidden) choices.firstElementChild?.click();
            }
        };
        find('.new-medicine').onclick = () => {
            pickNew = select;
            quick.reset();
            quick.elements.namedItem('name').value = row.medicine ? '' : search.value;
            quick.querySelector('[role=alert]').textContent = '';
            picker.hidden = true;
            bootstrap.Modal.getOrCreateInstance(modal).show();
        };
        find('.packs').onclick = () => { if (unit.value !== 'pack') setMode(false); };
        find('.loose').onclick = () => { if (unit.value === 'pack') setMode(true); };
        find('.purchase-remove-btn').onclick = () => { row.remove(); totals(); };
        select(initial.medicine);
        if (initial.bought_unit && initial.bought_unit !== 'pack') setMode(true);
        for (const [key, value] of Object.entries(initial)) {
            if (key === 'medicine' || value == null) continue;
            input(key).value = ['tax_percent', 'quantity_strips'].includes(key) ? Number(value) : value;
        }
        totals();
        return search;
    }

    document.addEventListener('click', event => {
        for (const picker of list.querySelectorAll('.picker')) {
            if (!picker.parentElement.contains(event.target)) picker.hidden = true;
        }
    });
    byId('addItem').onclick = () => addRow().focus();
    list.addEventListener('input', totals);
    const items = JSON.parse(byId('initialItems').textContent);
    (items.length ? items : [{}]).forEach(addRow);

    async function submit(event, alert, success) {
        event.preventDefault();
        const target = event.currentTarget;
        const button = target.querySelector('button[type=submit]');
        if (button.disabled) return;
        button.disabled = true;
        alert.textContent = '';
        try {
            const response = await fetch(target.action, {method: 'POST', body: new FormData(target),
                headers: {'X-Requested-With': 'XMLHttpRequest'}});
            const data = await response.json();
            if (!response.ok) alert.textContent = data.error;
            else success(data);
        } catch {
            alert.textContent = 'Could not verify the save. Check your connection and refresh before retrying.';
        } finally {
            button.disabled = false;
        }
    }
    quick.onsubmit = event => submit(event, quick.querySelector('[role=alert]'), med => {
        pickNew(med);
        bootstrap.Modal.getInstance(modal).hide();
    });
    form.onsubmit = event => submit(event, byId('billError'), data => location.assign(data.url));
})();
