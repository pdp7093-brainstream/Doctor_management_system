const itemsContainer = document.getElementById('itemsContainer');
const addItemBtn = document.getElementById('addItemBtn');
const purchaseItemTemplate = document.getElementById('purchase-item-template');
const medicineSearchUrl = "/medicine/search/";
const autocompleteTimers = new WeakMap();

function updateRemoveBtns() {
    const rows = itemsContainer.querySelectorAll('.purchase-item-row');
    rows.forEach(row => {
        const btn = row.querySelector('.remove-item-btn');
        if (btn) btn.disabled = rows.length === 1;
    });
}

function attachRemoveListener(row) {
    const btn = row.querySelector('.remove-item-btn');
    if (btn) {
        btn.addEventListener('click', function () {
            row.remove();
            updateRemoveBtns();
        });
    }
}

function createPurchaseItemRow(isInitial = false) {
    const row = purchaseItemTemplate.content.firstElementChild.cloneNode(true);
    if (!isInitial) {
        row.querySelector('.purchase-preselected-stock')?.remove();
        row.querySelector('.medicine-search').value = '';
        row.querySelector('.variant-id').value = '';
        row.querySelector('[name="unit_per_strip[]"]').value = '';
    }
    itemsContainer.appendChild(row);
    attachRemoveListener(row);
    updateRemoveBtns();
}

addItemBtn.addEventListener('click', function () {
    createPurchaseItemRow();
});

createPurchaseItemRow(true);

function hideAutocomplete(row) {
    const dropdown = row.querySelector('.autocomplete-list');
    if (!dropdown) return;
    dropdown.style.display = 'none';
    dropdown.innerHTML = '';
}

function showAutocompleteMessage(dropdown, message) {
    dropdown.innerHTML = '';
    const item = document.createElement('div');
    item.textContent = message;
    item.style.cssText = 'padding:10px 12px; color:#6c757d; font-size:0.86rem;';
    dropdown.appendChild(item);
    dropdown.style.display = 'block';
}

function renderMedicineResults(row, medicines) {
    const dropdown = row.querySelector('.autocomplete-list');
    dropdown.innerHTML = '';

    if (!medicines.length) {
        showAutocompleteMessage(dropdown, 'No medicine found');
        return;
    }

    medicines.forEach(medicine => {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'autocomplete-item';
        item.dataset.variantId = medicine.id;
        const label = [medicine.name, medicine.power].filter(Boolean).join(' ');
        const duplicate = medicines.some(other => other.id !== medicine.id &&
            other.name === medicine.name && other.power === medicine.power);
        item.dataset.medicineName = duplicate ? label + ' #' + medicine.id : label;
        item.style.cssText = 'width:100%; border:0; background:#fff; padding:10px 12px; text-align:left; cursor:pointer; border-bottom:1px solid #eef2f7;';

        const title = document.createElement('div');
        title.textContent = item.dataset.medicineName;
        title.style.cssText = 'font-weight:700; color:#1f2937; font-size:0.9rem;';

        const meta = document.createElement('div');
        meta.textContent = medicine.company || 'Generic';
        meta.style.cssText = 'font-size:0.78rem; color:#6b7280; margin-top:2px;';

        item.appendChild(title);
        item.appendChild(meta);
        item.addEventListener('mouseenter', () => item.style.background = '#f8fbff');
        item.addEventListener('mouseleave', () => item.style.background = '#fff');
        dropdown.appendChild(item);
    });

    dropdown.style.display = 'block';
}

function searchMedicines(input) {
    const row = input.closest('.purchase-item-row');
    const dropdown = row.querySelector('.autocomplete-list');
    const variantIdInput = row.querySelector('.variant-id');
    const query = input.value.trim();

    variantIdInput.value = '';

    if (!query) {
        // Still search with empty query to get top options
        // but we don't return early
    }

    showAutocompleteMessage(dropdown, 'Searching...');

    fetch(`${medicineSearchUrl}?q=${encodeURIComponent(query)}`)
        .then(response => {
            if (!response.ok) throw new Error('Search request failed');
            return response.json();
        })
        .then(medicines => {
            if (input.value.trim() !== query) return;
            renderMedicineResults(row, medicines);
        })
        .catch(() => {
            showAutocompleteMessage(dropdown, 'Unable to search medicines');
        });
}

document.addEventListener('keyup', function (e) {
    if (!e.target.classList.contains('medicine-search')) return;

    const input = e.target;
    const timer = autocompleteTimers.get(input);
    if (timer) clearTimeout(timer);

    autocompleteTimers.set(input, setTimeout(() => searchMedicines(input), 300));
});

document.addEventListener('focusin', function (e) {
    if (e.target.classList.contains('medicine-search')) {
        const input = e.target;
        const dropdown = input.closest('.purchase-item-row').querySelector('.autocomplete-list');
        // If dropdown is hidden or empty, trigger a search to show top options
        if (!dropdown.style.display || dropdown.style.display === 'none' || dropdown.innerHTML === '') {
            searchMedicines(input);
        }
    }
});

document.addEventListener('click', function (e) {
    const item = e.target.closest('.autocomplete-item');

    if (item) {
        const row = item.closest('.purchase-item-row');
        const variantId = item.dataset.variantId;
        const variantInput = row.querySelector('.variant-id');

        row.querySelector('.medicine-search').value = item.dataset.medicineName;
        variantInput.value = variantId;
        hideAutocomplete(row);
        return;
    }

    if (!e.target.closest('.autocomplete-list') && !e.target.classList.contains('medicine-search')) {
        itemsContainer.querySelectorAll('.purchase-item-row').forEach(row => hideAutocomplete(row));
    }
});

document.querySelector('form').addEventListener('submit', function (e) {
    const invalidRow = Array.from(itemsContainer.querySelectorAll('.purchase-item-row')).find(row => {
        return !row.querySelector('.variant-id').value;
    });

    if (invalidRow) {
        e.preventDefault();
        invalidRow.querySelector('.medicine-search').focus();
        alert('Please select a medicine from the search results.');
    }
});

updateRemoveBtns();
