
let selectedVariantId = null;
let selectedMedicineName = '';
let selectedMedicinePower = '';
let selectedMedicineType = '';
const sevanKaalLabels = {
    before_food: 'Before Food',
    after_food: 'After Food',
    empty_stomach: 'Empty Stomach',
    with_food: 'With Food',
    between_meals: 'Between Meals',
    bedtime: 'Bedtime'
};

// ===== Beautiful Toast Notification System =====
function showToast(message, type = 'info', duration = 3000) {
    const toastContainer = document.getElementById('toastContainer');
    const toastId = `toast-${Date.now()}`;

    // Define toast styles based on type
    const toastStyles = {
        'success': {
            bgColor: '#10b981',
            borderColor: '#059669',
            icon: 'check-circle-fill',
            emoji: '✓'
        },
        'danger': {
            bgColor: '#ef4444',
            borderColor: '#dc2626',
            icon: 'exclamation-circle-fill',
            emoji: '✕'
        },
        'warning': {
            bgColor: '#f59e0b',
            borderColor: '#d97706',
            icon: 'exclamation-triangle-fill',
            emoji: '!'
        },
        'info': {
            bgColor: '#3b82f6',
            borderColor: '#1d4ed8',
            icon: 'info-circle-fill',
            emoji: 'ℹ'
        }
    };

    const style = toastStyles[type] || toastStyles['info'];

    const toastHtml = `
                <div id="${toastId}" class="toast-custom animate-slide-in" style="
                    background: linear-gradient(135deg, ${style.bgColor} 0%, ${style.bgColor}dd 100%);
                    border-left: 4px solid ${style.borderColor};
                    border-radius: 8px;
                    padding: 14px 16px;
                    margin-bottom: 12px;
                    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
                    display: flex;
                    align-items: center;
                    gap: 12px;
                    min-width: 280px;
                    max-width: 380px;
                    color: white;
                    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
                    font-size: 14px;
                    font-weight: 500;
                    transition: all 0.3s cubic-bezier(0.23, 1, 0.320, 1);
                    position: relative;
                ">
                    <div class="toast-icon" style="
                        width: 28px;
                        height: 28px;
                        border-radius: 50%;
                        background: rgba(255, 255, 255, 0.2);
                        display: flex;
                        align-items: center;
                        justify-content: center;
                        flex-shrink: 0;
                        font-weight: bold;
                        font-size: 16px;
                    ">
                        ${style.emoji}
                    </div>
                    <div class="toast-content" style="flex: 1;">
                        ${message}
                    </div>
                    <button type="button" class="toast-close" style="
                        background: none;
                        border: none;
                        color: rgba(255, 255, 255, 0.7);
                        cursor: pointer;
                        padding: 0;
                        font-size: 16px;
                        width: 20px;
                        height: 20px;
                        display: flex;
                        align-items: center;
                        justify-content: center;
                        flex-shrink: 0;
                        transition: color 0.2s;
                    " onmouseover="this.style.color='white'" onmouseout="this.style.color='rgba(255,255,255,0.7)'">
                        ×
                    </button>
                </div>
            `;

    toastContainer.insertAdjacentHTML('beforeend', toastHtml);
    const toastEl = document.getElementById(toastId);

    // Close button functionality
    const closeBtn = toastEl.querySelector('.toast-close');
    closeBtn.addEventListener('click', () => {
        toastEl.classList.add('animate-slide-out');
        setTimeout(() => toastEl.remove(), 300);
    });

    // Auto-hide after duration
    const hideTimeout = setTimeout(() => {
        if (toastEl.parentElement) {
            toastEl.classList.add('animate-slide-out');
            setTimeout(() => toastEl.remove(), 300);
        }
    }, duration);

    // Cancel auto-hide if manually closed
    closeBtn.addEventListener('click', () => clearTimeout(hideTimeout));
}

const doseConfigs = JSON.parse(document.getElementById('doseConfigs').textContent);
const doseUnit = document.getElementById('modal_dose_unit');
const packCount = document.getElementById('modal_quantity');
const manualQty = document.getElementById('modal_manual');
const slots = ['morning', 'afternoon', 'evening', 'night'];
const doseFields = slots.map(name => document.getElementById('modal_' + name));
let editingRow = null;
let underfillConfirmed = false;
let pendingUnderfillClose = true;

const doseFormat = JSON.parse(document.getElementById('doseFormat').textContent);

function fillPattern(pattern, values) {
    return pattern.replace(/\{(\d+)\}/g, (_, index) => values[index]).trimEnd();
}

function doseText(value) {
    const n = Number(value);
    const suffix = doseFormat.fractions[n % 1];
    return suffix ? (Math.floor(n) || '') + suffix : String(n);
}

// Reuse the template filter's markup for live edits and quick-dose chips.
const doseFractions = new Map(Array.from(
    document.getElementById('doseFractions').content.children,
    span => [span.textContent, span]
));

function setDoseText(element, text) {
    element.replaceChildren(...Array.from(text, char => doseFractions.get(char)?.cloneNode(true) || char));
}

// Saved rows already contain the server-rendered label and tooltip.
function renderDoseSummary(row) {
    const stack = row.querySelector('.dosage-stack');
    const unit = row.querySelector('[name="dose_unit"]').value;
    const values = slots.map(slot => Number(row.querySelector('[name="' + slot + '"]').value));
    const label = document.createElement('strong');
    stack.replaceChildren(label);
    if (unit === 'apply') {
        label.textContent = doseFormat.external;
        return;
    }
    setDoseText(label, fillPattern(doseFormat.label, [...values.map(doseText), unit]));
    label.title = doseFormat.times;
    const factor = doseFormat.mlFactors[unit];
    if (!factor) return;
    const ml = values.map(value => Math.round(value * factor * 1e6));
    const daily = ml.reduce((sum, value) => sum + value, 0);
    label.title += '\n' + fillPattern(doseFormat.volumes, [...ml, daily].map(value => value / 1e6));
}

// Integer millionths match the precision accepted by the server.
function scaled(value) {
    const [whole, part = ''] = String(value).split('.');
    return BigInt(whole + part.padEnd(6, '0'));
}

function formatScaledAmount(value) {
    const raw = value.toString().padStart(7, '0');
    const whole = raw.slice(0, -6);
    const fraction = raw.slice(-6).replace(/0+$/, '');
    return fraction ? whole + '.' + fraction : whole;
}

const mixEditor = document.getElementById('mixEditor');
const mixParts = document.getElementById('mixParts');
const mixName = document.getElementById('mixName');
const mixPrice = document.getElementById('mixPrice');
const mixHidden = document.getElementById('mixHidden');
const mixCatalog = JSON.parse(document.getElementById('mixCatalog').textContent);
const mixChoices = new Map(mixCatalog.map(v => [
    [v.name, v.power, Number(v.size) + ' ' + v.unit, '#' + v.id].filter(Boolean).join(' · '), v
]));
doseConfigs.mix = {
    units: JSON.parse(document.getElementById('mixUnits').textContent),
    default: 'tsp', steps: ['0.5', '1', '1.5', '2']
};

function addIngredient(part = {}) {
    const row = document.createElement('div');
    row.className = 'row g-2 mb-2 align-items-center';
    row.innerHTML = `
        <div class="col-12 col-sm-6"><input class="form-control" type="search" placeholder="Search medicines" aria-label="Ingredient" list="mixChoices" autocomplete="off" required></div>
        <div class="col-9 col-sm-5"><div class="input-group">
            <input class="form-control" aria-label="Ingredient quantity" placeholder="Quantity" type="number" min="0.000001" max="999999.999999" step="0.000001" required>
            <span class="input-group-text">g</span>
        </div></div>
        <div class="col-3 col-sm-1"><button type="button" class="btn-close" aria-label="Remove ingredient"></button></div>
        <small class="text-danger" role="status"></small>`;
    if (part.id) {
        row.querySelector('input').value = [...mixChoices].find(([, v]) => v.id === part.id)?.[0] || '';
        row.querySelector('[type=number]').value = part.quantity;
    }
    row.querySelector('button').onclick = () => { row.remove(); readMix(); };
    mixParts.append(row);
}

function readMix() {
    const totals = {}, parts = [], labels = [];
    // Accumulate fractional paise exactly, then round the combined amount once.
    let numerator = 0n, denominator = 1n;
    for (const row of mixParts.children) {
        const [search, amount] = row.querySelectorAll('input');
        const v = mixChoices.get(search.value);
        const quantity = amount.value;
        const duplicate = v && parts.some(p => p.id === v.id);
        search.setCustomValidity(!v ? 'Pick a medicine from the list.' : duplicate ? 'Already included.' : '');
        row.querySelector('span').textContent = v?.unit || 'g';
        row.querySelector('small').textContent = v && Number(quantity) > Number(v.available)
            ? 'Only ' + Number(v.available) + ' ' + v.unit + ' in stock' : '';
        if (!v || duplicate || !amount.checkValidity()) continue;
        parts.push({id:v.id, quantity});
        labels.push(v.name + ' ' + quantity + ' ' + v.unit);
        totals[v.unit] = (totals[v.unit] || 0) + Number(quantity);
        const size = scaled(v.size);
        const paise = scaled(v.price) / 10000n;
        numerator = numerator * size + paise * scaled(Number(quantity).toFixed(6)) * denominator;
        denominator *= size;
    }
    const weight = Object.entries(totals).map(([u,q]) => Number(q.toFixed(6)) + ' ' + u).join(' + ') || '0 g';
    document.getElementById('mixTotal').textContent = 'Total ' + weight;
    const paise = (2n * numerator + denominator) / (2n * denominator);
    mixPrice.placeholder = (Number(paise) / 100).toFixed(2);
    const name = mixName.value.trim() || mixName.placeholder;
    return {data:{name, parts, hidden:mixHidden.checked, price:mixPrice.value},
        labels, weight, price:Number(mixPrice.value || mixPrice.placeholder)};
}

function showMix(data) {
    selectedVariantId = 'mix';
    if (!document.getElementById('mixChoices').children.length) {
        for (const key of mixChoices.keys()) document.getElementById('mixChoices').append(new Option(key, key));
    }
    mixParts.replaceChildren();
    (data?.parts || [{}, {}]).forEach(addIngredient);
    mixName.value = data?.name || '';
    const names = [...document.querySelectorAll('#medicineList [name="mix[]"]')]
        .filter(input => input.value).map(input => JSON.parse(input.value).name);
    let index = 1;
    while (names.includes('Mix ' + index)) index++;
    mixName.placeholder = 'Mix ' + index;
    mixHidden.checked = Boolean(data?.hidden);
    mixPrice.value = data?.price || '';
    readMix();
    if (!data) configureDose();
    mixName.focus();
}

function setMixMode(active) {
    const modal = document.getElementById('medicineModal');
    modal.querySelector('.modal-title').textContent = active ? 'Create Mix' : 'Add Medicine';
    mixEditor.hidden = !active;
    for (const node of [modal.querySelector('.search-box'), medicineResults, document.getElementById('modalQuantityPanel')]) {
        node.classList.toggle('d-none', active);
    }
}

mixParts.addEventListener('input', readMix);
document.getElementById('addPart').onclick = () => { addIngredient(); readMix(); };


function refreshPacks() {
    if (selectedVariantId === 'mix') {
        packCount.value = '1';
        packCount.readOnly = true;
        return;
    }
    const cfg = doseConfigs[selectedVariantId];
    if (!cfg) return;
    const external = doseUnit.value === 'apply';
    const factor = cfg.factors[doseUnit.value];
    const automatic = Boolean(!external && factor && cfg.size);
    const days = document.getElementById('modal_days').value;
    const summary = document.getElementById('quantitySummary');
    const manualWrap = document.getElementById('quantityManualWrap');
    const missingNote = document.getElementById('quantityMissingNote');
    const change = document.getElementById('quantityChange');
    const unitBadge = document.getElementById('modalDoseUnitBadge');
    const unitControl = document.getElementById('doseUnitControl');
    const singleUnit = cfg.units.length === 1;
    unitControl.hidden = singleUnit;
    unitBadge.hidden = !singleUnit;
    unitBadge.textContent = singleUnit ? doseUnit.value : '';
    const missingPackSize = !cfg.size;
    missingNote.hidden = !missingPackSize;
    document.getElementById('packSizeEditLink').href = cfg.edit_url || '#';
    doseFields.forEach(input => {
        input.closest('.col-md-3').hidden = external;
    });
    manualQty.disabled = !automatic;
    packCount.readOnly = automatic && !manualQty.checked;
    summary.hidden = !packCount.readOnly;
    manualWrap.hidden = packCount.readOnly;
    change.hidden = !automatic || manualQty.checked;
    if (packCount.readOnly) {
        packCount.value = '';
        if (doseFields.every(input => validDose(input.value)) && /^\d+$/.test(days)) {
            const total = doseFields.reduce((sum, input) => sum + scaled(input.value), 0n);
            const denominator = scaled(cfg.size) * 1000000n;
            const numerator = total * BigInt(days) * scaled(factor);
            if (numerator) {
                packCount.value = String((numerator + denominator - 1n) / denominator);
                const totalPackUnits = total * BigInt(days) * scaled(factor) / 1000000n;
                const amount = formatScaledAmount(totalPackUnits);
                const packCountText = packCount.value + ' ' + (packCount.value === '1' ? cfg.pack_name : cfg.pack_plural);
                document.getElementById('quantitySummaryText').textContent =
                    `${amount} ${cfg.pack} total → ${packCountText} (${cfg.size} ${cfg.pack} each)`;
            } else {
                document.getElementById('quantitySummaryText').textContent = 'Enter a dose and duration to calculate quantity';
            }
        }
    }
    updateQuantityFeedback(cfg);
}

function getPackRequirement(cfg = doseConfigs[selectedVariantId]) {
    if (!cfg?.size || doseUnit.value === 'apply' || !cfg.factors[doseUnit.value]) return null;
    const days = document.getElementById('modal_days').value;
    if (!/^\d+$/.test(days) || !doseFields.every(input => validDose(input.value))) return null;
    const total = doseFields.reduce((sum, input) => sum + scaled(input.value), 0n);
    const factor = scaled(cfg.factors[doseUnit.value]);
    const denominator = scaled(cfg.size) * 1000000n;
    const numerator = total * BigInt(days) * factor;
    if (!numerator) return null;
    return {
        packs: (numerator + denominator - 1n) / denominator,
        units: total * BigInt(days) * factor / 1000000n,
        unit: cfg.pack,
    };
}

function updateQuantityFeedback(cfg = doseConfigs[selectedVariantId]) {
    const warning = document.getElementById('quantityUnderfillWarning');
    const extra = document.getElementById('quantityExtraNote');
    warning.hidden = true;
    extra.hidden = true;
    underfillConfirmed = false;
    if (!cfg || packCount.readOnly || !/^\d+$/.test(packCount.value) || Number(packCount.value) < 1) return;
    const requirement = getPackRequirement(cfg);
    if (!requirement) return;
    const entered = BigInt(packCount.value);
    const needed = requirement.packs;
    const enteredUnits = entered * scaled(cfg.size);
    const amount = formatScaledAmount(requirement.units);
    const givenAmount = formatScaledAmount(enteredUnits);
    const neededText = `${needed} ${needed === 1n ? cfg.pack_name : cfg.pack_plural}`;
    const enteredText = `${entered} ${entered === 1n ? cfg.pack_name : cfg.pack_plural}`;
    if (entered < needed) {
        warning.hidden = false;
        document.getElementById('quantityUnderfillText').textContent =
            `Needs ${amount} ${cfg.pack} = ${neededText}. You are giving ${enteredText} (${givenAmount} ${cfg.pack}).`;
        document.getElementById('confirmUnderfill').textContent = `Give ${enteredText} anyway`;
    } else if (entered > needed) {
        extra.hidden = false;
        extra.textContent = `Needs ${neededText}; ${enteredText} entered.`;
    }
}

function validDose(value) {
    return /^(?:\d{1,6}(?:\.\d{0,6})?|\.\d{1,6})$/.test(value);
}

function configureDose() {
    const cfg = doseConfigs[selectedVariantId];
    doseUnit.replaceChildren(...cfg.units.map(u => new Option(u, u)));
    doseUnit.value = cfg.default || '';
    packCount.value = '';
    manualQty.checked = false;
    underfillConfirmed = false;
    document.getElementById('quantityUnderfillWarning').hidden = true;
    document.getElementById('quantityExtraNote').hidden = true;
    doseFields.forEach(input => {
        const chips = input.closest('.col-md-3').querySelector('.dose-steps');
        chips.replaceChildren(...cfg.steps.map(step => {
            const chip = document.createElement('button');
            chip.type = 'button';
            chip.className = 'btn btn-sm btn-outline-success px-2 py-1';
            setDoseText(chip, doseText(step));
            chip.addEventListener('click', () => {
                input.value = input.value === step ? '0' : step;
                refreshPacks();
            });
            return chip;
        }));
    });
    refreshPacks();
}

doseUnit.addEventListener('change', () => {
    packCount.value = '';
    manualQty.checked = false;
    refreshPacks();
});
document.getElementById('quantityChange').addEventListener('click', () => {
    manualQty.checked = true;
    refreshPacks();
    packCount.focus();
});
manualQty.addEventListener('change', refreshPacks);
packCount.addEventListener('input', () => updateQuantityFeedback());
document.getElementById('confirmUnderfill').addEventListener('click', () => {
    underfillConfirmed = true;
    saveMedicine(pendingUnderfillClose);
});
[...doseFields, document.getElementById('modal_days')].forEach(input =>
    input.addEventListener('input', refreshPacks)
);

function editDose(row) {
    editingRow = row;
    const read = name => row.querySelector('[name="' + name + '"]').value;
    selectedVariantId = read('variant_id[]');
    if (selectedVariantId === 'mix') showMix(JSON.parse(read('mix[]')));
    selectedMedicineName = row.querySelector('.medicine-title').textContent;
    selectedMedicinePower = row.querySelector('.medicine-strength')?.textContent || '';
    selectedMedicineType = row.querySelector('.medicine-type')?.textContent || '';
    configureDose();
    for (const name of [...slots, 'days', 'meal', 'anupana', 'medicine_notes']) {
        document.getElementById('modal_' + name).value = read(name);
    }
    doseUnit.value = read('dose_unit') || doseConfigs[selectedVariantId].default;
    manualQty.checked = Boolean(read('quantity'));
    if (selectedVariantId === 'mix') return;
    packCount.value = read('quantity');
    document.getElementById('selectedMedicineName').textContent = [selectedMedicineName, selectedMedicinePower].join(' ').trim();
    document.getElementById('selectedMedicineInfo').style.setProperty('display', 'flex', 'important');
    refreshPacks();
}


// ===== Medicine Form Validation =====
function validateMedicineForm() {
    // Check if medicine is selected
    if (!selectedVariantId) {
        showToast('Please select a medicine first', 'warning');
        return false;
    }

    if (!doseUnit.value || !packCount.value || !packCount.checkValidity() || Number(packCount.value) < 1) {
        showToast('Select a unit and enter a positive whole quantity.', 'warning');
        return false;
    }
    if (doseUnit.value !== 'apply' && !doseFields.every(input => validDose(input.value))) {
        showToast('Enter a non-negative number in each dose slot.', 'warning');
        return false;
    }
    const [morning, afternoon, evening, night] = doseFields.map(input => Number(input.value));

    // Check if at least one timing is selected
    if (doseUnit.value !== 'apply' && morning === 0 && afternoon === 0 && evening === 0 && night === 0) {
        showToast('Please select at least one timing (Morning, Afternoon, Evening, or Night)', 'warning');
        return false;
    }

    // Check if Sevan Kaal is selected.
    const meal = document.getElementById('modal_meal').value;
    if (!meal || meal.trim() === '') {
        showToast('Please select Sevan Kaal', 'warning');
        return false;
    }

    // Check duration
    const days = parseInt(document.getElementById('modal_days').value) || 0;
    if (days <= 0 || !document.getElementById('modal_days').checkValidity()) {
        showToast('Please enter a valid duration (greater than 0)', 'warning');
        return false;
    }

    return true;
}

function shortenIngredient(chip) {
    const shortName = chip.title.replace(/\b(?:churna|test)\b/gi, '').replace(/\s+/g, ' ').trim();
    if (shortName) chip.textContent = shortName + chip.textContent.slice(chip.title.length);
}

document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('#medicineList .mix-chip').forEach(shortenIngredient);
    updateCounts();
    initDietAdviceEditor();
    // Bootstrap tooltips init
    document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(el => {
        new bootstrap.Tooltip(el);
    });
    document.getElementById('medicineModal').addEventListener('shown.bs.modal', event => {
        resetModalForm();
        if (event.relatedTarget?.hasAttribute('data-create-mix')) {
            setMixMode(true);
            showMix();
        } else if (event.relatedTarget?.hasAttribute('data-edit-dose')) {
            const isMix = event.relatedTarget.closest('tr').querySelector('[name="variant_id[]"]').value === 'mix';
            setMixMode(isMix);
            if (isMix) document.querySelector('#medicineModal .modal-title').textContent = 'Edit Mix';
            editDose(event.relatedTarget.closest('tr'));
            document.getElementById('saveDose').textContent = 'Save changes';
        } else {
            document.getElementById('modalSearchInput').focus();
        }
    });
    document.getElementById('medicineModal').addEventListener('hidden.bs.modal', () => {
        resetModalForm();
    });
});

function initDietAdviceEditor() {
    const card = document.querySelector('.advice-card');
    if (!card) return;

    function syncValue(column) {
        const items = Array.from(column.querySelectorAll('.advice-chip-label'), el => el.textContent.trim());
        column.querySelector('.advice-value').value = items.join('\n');
    }

    function addItem(column, value) {
        const item = value.trim().slice(0, 100);
        if (!item || item.toLowerCase() === 'none') return;
        const labels = Array.from(column.querySelectorAll('.advice-chip-label'), el => el.textContent.trim());
        if (labels.length >= 50 || labels.some(label => label.toLowerCase() === item.toLowerCase())) return;

        const chip = document.createElement('span');
        chip.className = 'advice-chip';
        const label = document.createElement('span');
        label.className = 'advice-chip-label';
        label.textContent = item;
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'advice-remove';
        remove.setAttribute('aria-label', `Remove ${item}`);
        remove.textContent = '×';
        chip.append(label, remove);
        column.querySelector('.advice-items').appendChild(chip);
        syncValue(column);
    }

    card.querySelectorAll('.advice-column').forEach(syncValue);
    card.addEventListener('click', event => {
        const column = event.target.closest('.advice-column');
        if (!column) return;
        if (event.target.closest('.advice-remove')) {
            event.target.closest('.advice-chip').remove();
            syncValue(column);
        } else if (event.target.closest('.advice-add')) {
            const input = column.querySelector('.advice-input');
            addItem(column, input.value);
            input.value = '';
        } else {
            const suggestion = event.target.closest('[data-advice-suggestion]');
            if (suggestion) addItem(column, suggestion.dataset.adviceSuggestion);
        }
    });
    card.querySelectorAll('.advice-input').forEach(input => input.addEventListener('keydown', event => {
        if (event.key === 'Enter') {
            event.preventDefault();
            input.closest('.advice-column').querySelector('.advice-add').click();
        }
    }));
}

function resetModalForm() {
    setMixMode(false);
    editingRow = null;
    document.getElementById('saveDose').textContent = 'Add to List';
    doseUnit.replaceChildren();
    packCount.value = '';
    packCount.readOnly = false;
    manualQty.checked = false;
    underfillConfirmed = false;
    pendingUnderfillClose = true;
    document.getElementById('quantityUnderfillWarning').hidden = true;
    document.getElementById('quantityExtraNote').hidden = true;
    document.getElementById('quantityHint').textContent = '';
    doseFields.forEach(input => {
        input.closest('.col-md-3').hidden = false;
        input.closest('.col-md-3').querySelector('.dose-steps').replaceChildren();
    });
    try {
        selectedVariantId = null;
        selectedMedicineName = '';
        selectedMedicinePower = '';
        selectedMedicineType = '';
        document.getElementById('modalSearchInput').value = '';
        document.getElementById('modalSearchResults').innerHTML =
            '<div class="text-center py-4 text-muted border rounded-3 border-dashed"><p class="mb-0 small">Type to search medicines...</p></div>';

        const infoBox = document.getElementById('selectedMedicineInfo');
        if (infoBox) {
            infoBox.style.setProperty('display', 'none', 'important');
        }

        document.getElementById('modal_morning').value = 0;
        document.getElementById('modal_afternoon').value = 0;
        document.getElementById('modal_evening').value = 0;
        document.getElementById('modal_night').value = 0;
        document.getElementById('modal_days').value = 7;
        document.getElementById('modal_meal').value = 'after_food';
        document.getElementById('modal_anupana').value = '';
        document.getElementById('modal_medicine_notes').value = '';

        document.querySelectorAll('.medicine-choice').forEach(c => c.classList.remove('selected'));
    } catch (e) {
        console.error("Error in resetModalForm:", e);
    }
}

// ---- Search ----
let searchTimer;
const medicineResults = document.getElementById('modalSearchResults');
medicineResults.addEventListener('click', function (event) {
    const chip = event.target.closest('.medicine-choice');
    if (!chip || !medicineResults.contains(chip) || chip.disabled) return;
    const variantId = chip.dataset.variantId;
    if (!variantId) return;
    selectVariant(variantId, chip.dataset.name, chip);
});

document.getElementById('modalSearchInput').addEventListener('input', function () {
    const query = this.value.trim();
    const container = document.getElementById('modalSearchResults');

    if (query.length < 2) {
        container.innerHTML = '<div class="text-center py-4 text-muted border rounded-3 border-dashed"><p class="mb-0 small">Type to search medicines...</p></div>';
        return;
    }

    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
        fetch(`/medicine/search/?q=${encodeURIComponent(query)}&grouped=1`)
            .then(res => res.json())
            .then(data => {
                data.medicines.forEach(med => med.variants.forEach(v => { doseConfigs[v.id] = v.dose; }));
                if (!data.medicines.length) {
                    container.innerHTML = '<div class="text-center py-4 text-muted">No medicines found.</div>';
                    return;
                }
                container.innerHTML = data.medicines.flatMap(med => med.variants.map(v => {
                    const name = [med.name, v.power].filter(Boolean).join(' ');
                    const duplicate = med.variants.some(other => other.id !== v.id && other.power === v.power);
                    const available = v.stock > 0 && Number(v.price) > 0;
                    const status = !Number(v.price) ? 'Price not set' : v.stock > 0 ? v.stock + ' in stock' : 'Out of stock';
                    return `<button type="button" class="medicine-choice med-result-item w-100 text-start d-flex justify-content-between align-items-center gap-2"
                                data-variant-id="${v.id}" data-name="${escapeAttr(name)}" data-medicine="${escapeAttr(med.name)}"
                                data-power="${escapeAttr(v.power)}" data-type="${escapeAttr(med.type)}" ${available ? '' : 'disabled'}>
                                <span><strong class="d-block">${escapeHtml(name)}${duplicate ? ' #' + v.id : ''}</strong>
                                <small class="text-muted">${escapeHtml([med.type, med.company].filter(Boolean).join(' · '))}</small></span>
                                <small class="text-muted">${escapeHtml(status)}</small>
                            </button>`;
                })).join('');
            });
    }, 300);
});

function selectVariant(id, name, el) {
    document.querySelectorAll('.medicine-choice').forEach(c => c.classList.remove('selected'));
    el.classList.add('selected');
    selectedVariantId = id;
    configureDose();
    selectedMedicineName = el.dataset.medicine || name;
    selectedMedicinePower = el.dataset.power || '';
    selectedMedicineType = el.dataset.type || '';
    const info = document.getElementById('selectedMedicineInfo');
    document.getElementById('selectedMedicineName').textContent = name;
    info.style.setProperty('display', 'flex', 'important');
}

function clearSelectedMedicine() {
    selectedVariantId = null;
    selectedMedicineName = '';
    selectedMedicinePower = '';
    selectedMedicineType = '';
    document.getElementById('selectedMedicineInfo').style.setProperty('display', 'none', 'important');
    document.querySelectorAll('.medicine-choice').forEach(c => c.classList.remove('selected'));
}

function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

function escapeAttr(value) {
    return escapeHtml(value).replace(/`/g, '&#096;');
}

let savingRow = false;
let confirmedShortageSubmit = false;
let pendingSubmitter = null;
let shortageModalAction = '';
let pendingShortageRows = [];
document.getElementById('visitForm').addEventListener('submit', event => {
    if (savingRow) {
        event.preventDefault();
        showToast('Wait for the prescription row to save.', 'warning');
        return;
    }
    if (confirmedShortageSubmit) {
        confirmedShortageSubmit = false;
        return;
    }
    const shortages = getPrescriptionShortages();
    if (!shortages.length) return;
    event.preventDefault();
    pendingSubmitter = event.submitter;
    pendingShortageRows = shortages;
    renderShortageConfirm(shortages);
    bootstrap.Modal.getOrCreateInstance(document.getElementById('shortageConfirmModal')).show();
});

function rowValues(row) {
    const read = name => row.querySelector(`[name="${name}"]`)?.value || '';
    const slots = ['morning', 'afternoon', 'evening', 'night'].map(read);
    const days = read('days');
    return {read, slots, days, unit: read('dose_unit')};
}

function getPrescriptionShortages() {
    const shortages = [];
    document.querySelectorAll('#medicineList > .prescription-row').forEach(row => {
        const {read, slots, days, unit} = rowValues(row);
        const variantId = read('variant_id[]');
        const dose = `${slots.map(doseText).join('–')} × ${days} days`;
        const title = row.querySelector('.medicine-title')?.textContent.trim() || 'Medicine';
        const strength = row.querySelector('.medicine-strength')?.textContent.trim();
        if (variantId === 'mix') {
            const shortage = getMixShortage(row, read, slots, days, unit);
            if (shortage) shortages.push({row, title, strength: '', dose, ...shortage});
            return;
        }
        const cfg = doseConfigs[variantId];
        const requirement = packRequirementFor(slots, unit, days, cfg);
        const override = read('quantity');
        if (!requirement || !override) return;
        const given = BigInt(override);
        if (given >= requirement.packs) return;
        const neededText = `${formatScaledAmount(requirement.units)} ${requirement.unit} = ${requirement.packs} ${requirement.packs === 1n ? cfg.pack_name : cfg.pack_plural}`;
        const givenText = `${given} ${given === 1n ? cfg.pack_name : cfg.pack_plural} (${formatScaledAmount(given * scaled(cfg.size))} ${cfg.pack})`;
        shortages.push({row, title, strength, dose, needed: `Needed: ${neededText}`, giving: `Giving: ${givenText}`});
    });
    return shortages;
}

function packRequirementFor(slots, unit, days, cfg) {
    if (!cfg?.size || !cfg.factors?.[unit] || !/^\d+$/.test(days)
        || !slots.every(validDose)) return null;
    const total = slots.reduce((sum, value) => sum + scaled(value), 0n);
    const factor = scaled(cfg.factors[unit]);
    const denominator = scaled(cfg.size) * 1000000n;
    const numerator = total * BigInt(days) * factor;
    if (!numerator) return null;
    return {
        packs: (numerator + denominator - 1n) / denominator,
        units: total * BigInt(days) * factor / 1000000n,
        unit: cfg.pack,
    };
}

function getMixShortage(row, read, slots, days, unit) {
    const conversions = {
        g: ['g', '1'], mg: ['g', '0.001'], ratti: ['g', '0.1215'], masha: ['g', '0.972'],
        ml: ['ml', '1'], tsp: ['ml', '5'],
    };
    const doseConversion = conversions[unit];
    if (!doseConversion || !/^\d+$/.test(days) || !slots.every(validDose)) return null;
    let batch = 0n;
    let parts;
    try { parts = JSON.parse(read('mix[]')).parts || []; } catch { return null; }
    for (const part of parts) {
        const ingredient = mixCatalog.find(item => item.id === Number(part.id));
        const conversion = conversions[ingredient?.unit];
        if (conversion?.[0] === doseConversion[0]) {
            batch += scaled(part.quantity) * scaled(conversion[1]) / 1000000n;
        }
    }
    if (!batch) return null;
    const total = slots.reduce((sum, value) => sum + scaled(value), 0n);
    const needed = total * BigInt(days) * scaled(doseConversion[1]) / 1000000n;
    if (needed <= batch) return null;
    const batches = (needed + batch - 1n) / batch;
    return {
        needed: `Batch: ${formatScaledAmount(batch)} ${doseConversion[0]} · Needed: ${formatScaledAmount(needed)} ${doseConversion[0]} = ${batches} batches`,
        giving: `Giving: 1 batch (${formatScaledAmount(batch)} ${doseConversion[0]})`,
    };
}

function renderShortageConfirm(shortages) {
    const list = document.getElementById('shortageConfirmList');
    list.replaceChildren(...shortages.map(item => {
        const card = document.createElement('article');
        card.className = 'rx-shortage-card';
        const heading = document.createElement('strong');
        heading.textContent = [item.title, item.strength].filter(Boolean).join(' · ');
        const dose = document.createElement('div');
        dose.className = 'rx-shortage-dose';
        dose.textContent = item.dose;
        const needed = document.createElement('div');
        needed.textContent = item.needed;
        const giving = document.createElement('div');
        giving.textContent = item.giving;
        card.append(heading, dose, needed, giving);
        return card;
    }));
}

const shortageConfirmModal = document.getElementById('shortageConfirmModal');
shortageConfirmModal.addEventListener('hidden.bs.modal', () => {
    if (shortageModalAction === 'confirm') {
        confirmedShortageSubmit = true;
        if (pendingSubmitter) document.getElementById('visitForm').requestSubmit(pendingSubmitter);
        else document.getElementById('visitForm').requestSubmit();
        confirmedShortageSubmit = false;
    } else if (shortageModalAction === 'back') {
        const row = pendingShortageRows[0]?.row;
        if (row) {
            const rowIndex = getMedicineRows().indexOf(row);
            if (rowIndex >= 0) showPage(Math.floor(rowIndex / rowsPerPage) + 1);
            row.classList.add('rx-shortage-target');
            row.scrollIntoView({behavior: 'smooth', block: 'center'});
            row.setAttribute('tabindex', '-1');
            row.focus({preventScroll: true});
            setTimeout(() => row.classList.remove('rx-shortage-target'), 2600);
        }
    }
    shortageModalAction = '';
});
document.getElementById('shortageGoBack').addEventListener('click', () => {
    shortageModalAction = 'back';
    bootstrap.Modal.getInstance(shortageConfirmModal).hide();
});
document.getElementById('shortageConfirmSave').addEventListener('click', () => {
    shortageModalAction = 'confirm';
    bootstrap.Modal.getInstance(shortageConfirmModal).hide();
});
document.getElementById('medicineModal').addEventListener('hide.bs.modal', event => {
    if (savingRow) event.preventDefault();
});

async function persistRows(action, rows) {
    if (savingRow) return null;
    const data = new FormData();
    data.set('csrfmiddlewaretoken', document.querySelector('#visitForm [name=csrfmiddlewaretoken]').value);
    data.set('row_action', action);
    for (const row of rows) {
        if (action === 'continue') {
            data.append('source_id', row.value);
            continue;
        }
        const id = row.querySelector('[name="item_id[]"]').value;
        if (action === 'delete') {
            if (id) data.append('item_id[]', id);
            continue;
        }
        if (!id && action === 'toggle') return true;
        for (const input of row.querySelectorAll('input[type=hidden][name]')) {
            data.append(input.name, input.value);
        }
        if (row.querySelector('.toggle-input').checked) data.set('should_deduct[]', '0');
    }
    if (!data.has('item_id[]') && !data.has('source_id')) return true;
    savingRow = true;
    const controls = [...document.querySelectorAll(
        '#completeBtn, #medicineList button, #medicineList .toggle-input, #medicineModal button, #continueModal button, #bulkDeletePrescriptionBtn'
    )].filter(control => !control.disabled);
    controls.forEach(control => control.disabled = true);
    try {
        const response = await fetch(location.pathname, {method:'POST', body:data, mode:'same-origin'});
        const result = await response.json();
        if (!response.ok) {
            showToast(escapeHtml(result.error || 'Could not save prescription.'), 'error');
            return null;
        }
        return result;
    } catch {
        showToast('Could not confirm the change. Refresh to check the prescription.', 'error');
        return null;
    } finally {
        savingRow = false;
        controls.forEach(control => control.disabled = false);
    }
}

const continueModal = document.getElementById('continueModal');
if (continueModal) {
    const history = document.getElementById('previousItems');
    const status = document.getElementById('continueStatus');
    const submit = document.getElementById('continueSelected');
    const search = document.getElementById('continueSearch');
    const selected = () => [...history.querySelectorAll('input:checked')];
    const updateContinueCount = () => {
        const count = selected().length;
        submit.disabled = !count;
        status.textContent = count + ' selected';
        submit.textContent = `Continue ${count} ${count === 1 ? 'medicine' : 'medicines'}`;
        history.querySelectorAll('.continue-visit-card').forEach(card => {
            const available = [...card.querySelectorAll('.continue-checkbox:not(:disabled)')];
            const checked = available.filter(input => input.checked).length;
            const control = card.querySelector('.continue-select-all');
            if (control) {
                control.textContent = checked === available.length && checked ? 'Clear selection' : 'Select all';
                control.setAttribute('aria-pressed', String(available.length > 0 && checked === available.length));
            }
        });
    };
    const renderHistory = data => {
        if (!data || !Array.isArray(data.visits)) throw Error('Invalid prescription history response');
        const fragment = document.createDocumentFragment();
        data.visits.forEach((visit, index) => {
            const card = document.createElement('details');
            card.className = 'continue-visit-card';
            card.open = index === 0;
            const heading = document.createElement('summary');
            heading.className = 'continue-visit-head';
            const title = document.createElement('span');
            title.className = 'continue-visit-title';
            const date = new Date(`${visit.date}T12:00:00`).toLocaleDateString(undefined, {day:'numeric', month:'short', year:'numeric'});
            title.textContent = `Visit ${visit.id} · ${date}${visit.diagnosis ? ` · Dx: ${visit.diagnosis}` : ''}`;
            const tools = document.createElement('span');
            tools.className = 'continue-visit-tools';
            const count = document.createElement('span');
            count.className = 'continue-item-count';
            count.textContent = `${visit.items.length} item${visit.items.length === 1 ? '' : 's'}`;
            const selectAll = document.createElement('button');
            selectAll.type = 'button';
            selectAll.className = 'continue-select-all';
            selectAll.textContent = 'Select all';
            selectAll.setAttribute('aria-pressed', 'false');
            tools.append(count, selectAll);
            heading.append(title, tools);
            const rows = document.createElement('div');
            rows.className = 'continue-visit-items';
            visit.items.forEach(item => {
                const row = document.createElement('label');
                row.className = `continue-item-row${item.unavailable ? ' is-unavailable' : ''}`;
                const checkbox = document.createElement('input');
                checkbox.type = 'checkbox';
                checkbox.className = 'continue-checkbox';
                checkbox.name = 'source_id';
                checkbox.value = item.id;
                checkbox.dataset.number = item.number;
                checkbox.disabled = Boolean(item.unavailable);
                const copy = document.createElement('span');
                copy.className = 'continue-item-copy';
                const itemHeading = document.createElement('span');
                itemHeading.className = 'continue-item-heading';
                const number = document.createElement('span');
                number.className = 'continue-number';
                number.textContent = `No. ${item.number}`;
                const name = document.createElement('strong');
                name.textContent = item.name;
                itemHeading.append(number, name);
                if (item.strength) {
                    const strength = document.createElement('span');
                    strength.className = 'continue-strength';
                    strength.textContent = item.strength;
                    itemHeading.append(strength);
                }
                copy.append(itemHeading);
                if (item.mix_parts?.length) {
                    const chips = document.createElement('span');
                    chips.className = 'continue-mix-chips';
                    item.mix_parts.forEach(part => {
                        const chip = document.createElement('span');
                        chip.textContent = `${part.name} · ${part.quantity} ${part.unit}`;
                        chips.append(chip);
                    });
                    copy.append(chips);
                }
                const dose = document.createElement('small');
                dose.className = 'continue-dose';
                dose.textContent = item.dose;
                copy.append(dose);
                if (item.unavailable || item.warning) {
                    const note = document.createElement('small');
                    note.className = item.already_added_as ? 'continue-already' : (item.unavailable ? 'continue-already' : 'continue-warning');
                    if (item.already_added_as) {
                        note.textContent = `✓ Already added as No. ${item.already_added_as}`;
                    } else {
                        note.textContent = item.warning || 'Unavailable';
                    }
                    copy.append(note);
                }
                row.append(checkbox, copy);
                rows.append(row);
            });
            card.append(heading, rows);
            fragment.append(card);
        });
        history.replaceChildren(fragment);
    };

    continueModal.addEventListener('show.bs.modal', async () => {
        history.textContent = 'Loading earlier items…';
        submit.disabled = true;
        submit.textContent = 'Continue 0 medicines';
        status.textContent = '0 selected';
        search.value = '';
        try {
            const response = await fetch(location.pathname + '?history=medicines', {
                mode: 'same-origin',
                headers: {'Accept': 'application/json'},
            });
            if (!response.ok || response.redirected) throw Error();
            renderHistory(await response.json());
            updateContinueCount();
        } catch (error) {
            console.error('Unable to load earlier prescription items', error);
            history.textContent = 'Unable to load earlier items. Close and try again.';
        }
    });
    history.addEventListener('change', event => {
        const input = event.target;
        if (input.checked) {
            for (const other of selected()) {
                if (input !== other && input.dataset.number === other.dataset.number) other.checked = false;
            }
        }
        updateContinueCount();
    });
    history.addEventListener('click', event => {
        const control = event.target.closest('.continue-select-all');
        if (!control) return;
        event.preventDefault();
        event.stopPropagation();
        const card = control.closest('.continue-visit-card');
        const inputs = [...card.querySelectorAll('.continue-checkbox:not(:disabled)')];
        const selectAll = !inputs.length || inputs.some(input => !input.checked);
        inputs.forEach(input => { input.checked = selectAll; });
        updateContinueCount();
    });
    search.addEventListener('input', () => {
        const query = search.value.trim().toLocaleLowerCase();
        history.querySelectorAll('.continue-item-row').forEach(row => {
            row.hidden = query && !row.textContent.toLocaleLowerCase().includes(query);
        });
        history.querySelectorAll('.continue-visit-card').forEach(card => {
            const visible = [...card.querySelectorAll('.continue-item-row')].some(row => !row.hidden);
            card.hidden = !visible;
            if (visible && query) card.open = true;
        });
    });
    continueModal.addEventListener('hide.bs.modal', event => {
        if (savingRow) event.preventDefault();
    });
    submit.addEventListener('click', async () => {
        const result = await persistRows('continue', selected());
        if (!result) return;
        if (!result.html.trim()) {
            status.textContent = result.warnings.join(' ');
            return;
        }
        Object.assign(doseConfigs, result.configs);
        const list = document.getElementById('medicineList');
        const additions = document.createElement('tbody');
        additions.innerHTML = result.html;
        additions.querySelectorAll('.mix-chip').forEach(shortenIngredient);
        list.append(...additions.children);
        list.append(...getMedicineRows().sort((a, b) =>
            b.dataset.continued - a.dataset.continued || a.dataset.serial - b.dataset.serial));
        reindexDeductRows();
        document.getElementById('emptyMessage').style.display = 'none';
        currentPage = 1;
        updateCounts();
        bootstrap.Modal.getInstance(continueModal).hide();
        if (result.warnings.length) showToast(escapeHtml(result.warnings.join(' ')), 'warning', 5000);
    });
}

async function changeStockToggle(toggle) {
    if (!await persistRows('toggle', [toggle.closest('tr')])) toggle.checked = !toggle.checked;
    updateCounts();
}

async function saveMedicine(close) {
    const mix = selectedVariantId === 'mix' ? readMix() : null;
    if (mix) {
        for (const input of mixEditor.querySelectorAll('input')) {
            if (!input.reportValidity()) return;
        }
        if (mix.data.parts.length < 2) {
            showToast('Choose at least two ingredients.', 'warning');
            return;
        }
        selectedMedicineName = mix.data.name;
        selectedMedicinePower = '';
        selectedMedicineType = '';
    }
    if (!validateMedicineForm()) {
        return;
    }
    if (!mix) {
        const requirement = getPackRequirement();
        const entered = /^\d+$/.test(packCount.value) ? BigInt(packCount.value) : null;
        if (requirement && entered !== null && entered < requirement.packs) {
            pendingUnderfillClose = close;
            document.getElementById('quantityUnderfillWarning').hidden = false;
            if (!underfillConfirmed) return;
        } else {
            underfillConfirmed = false;
        }
    }

    const days = document.getElementById('modal_days').value;
    const unit = doseUnit.value;
    const [m, a, e, n] = doseFields.map(input => unit === 'apply' ? '0' : String(Number(input.value)));
    const quantity = packCount.value;
    const cfg = doseConfigs[selectedVariantId];
    const qtyText = mix ? mix.weight : quantity + ' ' + (quantity === '1' ? cfg.pack_name : cfg.pack_plural);
    const packRequirement = mix ? null : getPackRequirement(cfg);
    const isUnderfilled = Boolean(packRequirement && BigInt(quantity) < packRequirement.packs);
    const rowQtyText = isUnderfilled
        ? `${quantity} ${quantity === '1' ? cfg.pack_name : cfg.pack_plural} · needs ${packRequirement.packs}`
        : qtyText;
    const meal = document.getElementById('modal_meal').value;
    const anupana = document.getElementById('modal_anupana').value.trim();
    const medicineNotes = document.getElementById('modal_medicine_notes').value.trim();
    const mealLabel = sevanKaalLabels[meal] || '';

    const shouldDeduct = editingRow ? editingRow.querySelector('.toggle-input').checked : true;
    const rowIndex = document.querySelectorAll('#medicineList > tr').length;


    const row = `
                <tr class="prescription-row">
                    <td class="select-col" data-label="Select">
                        <input type="checkbox" class="form-check-input prescription-checkbox" onchange="updatePrescriptionBulkDeleteBtn()">
                    </td>
                    <td class="medicine-cell" data-label="Medicine">
                        <div class="medicine-name"><span class="medicine-title"></span>${mix ? ' <span class="mix-pill">MIX</span>' : ''}${mix?.data.hidden ? ' <small class="text-muted fw-normal text-nowrap" title="Ingredients are not printed or shown to the patient/biller"><i class="bi bi-lock" aria-hidden="true"></i> Hidden on print</small>' : ''}</div>
                        <div class="medicine-meta">${mix ? '<div class="mix-parts"></div>' : '<span class="medicine-strength"></span><span class="medicine-type"></span>'}${medicineNotes ? `<span class="medicine-notes" title="${escapeAttr(medicineNotes)}"><i class="bi bi-journal-text"></i> ${escapeHtml(medicineNotes)}</span>` : ''}</div>
                        <input type="hidden" name="mix[]" value="${mix ? escapeAttr(JSON.stringify(mix.data)) : ''}">
                        <input type="hidden" name="variant_id[]" value="${selectedVariantId}">
                        <input type="hidden" name="item_id[]" value="">
                        <input type="hidden" name="medicine_notes" value="${escapeAttr(medicineNotes)}">
                    </td>
                    <td class="dosage-cell" data-label="Dosage">
                        <div class="dosage-stack"></div>
                        <input type="hidden" name="dose_unit" value="${escapeAttr(unit)}">
                        <input type="hidden" name="quantity" value="${packCount.readOnly ? '' : quantity}">
                        <input type="hidden" name="morning" value="${m}"><input type="hidden" name="afternoon" value="${a}"><input type="hidden" name="evening" value="${e}"><input type="hidden" name="night" value="${n}">
                    </td>
                    <td class="timing-cell" data-label="Timing">
                        <span class="rx-timing" data-meal="${escapeAttr(meal)}">${escapeHtml(mealLabel || '—')}</span>
                        ${anupana ? `<span class="small text-muted d-inline-block">with ${escapeHtml(anupana)}</span>` : ''}
                        <input type="hidden" name="meal" value="${meal}">
                        <input type="hidden" name="anupana" value="${escapeAttr(anupana)}">
                    </td>
                    <td class="duration-cell" data-label="Duration"><div>${days} ${Number(days) === 1 ? 'day' : 'days'}</div><div class="duration-total${isUnderfilled ? ' is-underfilled' : ''}">${escapeHtml(rowQtyText)}${mix ? ' · ₹' + mix.price : ''}</div><input type="hidden" name="days" value="${days}"></td>
                    <td class="stock-cell" data-label="Stock">
                        <label class="toggle-switch" title="Deduct stock">
                            <input 
                                type="checkbox" 
                                name="should_deduct[]" 
                                value="${rowIndex}"
                                class="toggle-input" aria-label="Deduct stock"
                                ${shouldDeduct ? 'checked' : ''}
                                onchange="changeStockToggle(this)"
                            >
                            <span class="toggle-slider"></span>
                        </label>
                        <span class="stock-status" hidden>Skip</span>
                    </td>
                    <td class="action-cell" data-label="Action">
                        <div class="action-btns"><button type="button" class="btn-act" data-bs-toggle="modal" data-bs-target="#medicineModal" data-edit-dose aria-label="Edit dose"><i class="bi bi-pencil"></i></button>
                        <button type="button" class="btn-act btn-act-delete" title="Delete" aria-label="Delete" onclick="removeMedicineRow(this)">
                            <i class="bi bi-trash"></i>
                        </button></div>
                    </td>
                </tr>`;

    const template = document.createElement('template');
    template.innerHTML = row.trim();
    const addedRow = template.content.firstElementChild;
    const identity = addedRow.querySelector('[name="item_id[]"]');
    if (editingRow) identity.value = editingRow.querySelector('[name="item_id[]"]').value;
    renderDoseSummary(addedRow);
    addedRow.querySelector('.medicine-title').textContent = selectedMedicineName;
    if (mix) {
        mix.labels.forEach((label, index) => {
            const chip = document.createElement('span');
            chip.className = 'mix-chip';
            chip.title = mixCatalog.find(v => v.id === mix.data.parts[index].id).name;
            chip.textContent = label;
            shortenIngredient(chip);
            addedRow.querySelector('.mix-parts').append(chip);
        });
    } else {
        addedRow.querySelector('.medicine-strength').textContent = selectedMedicinePower;
        addedRow.querySelector('.medicine-type').textContent = selectedMedicineType;
    }
    const saved = await persistRows('save', [addedRow]);
    if (!saved) return;
    identity.value = saved.id;
    addedRow.dataset.serial = saved.sr_no;
    addedRow.dataset.continued = saved.continued ? '1' : '0';
    const serial = document.createElement('span');
    serial.className = saved.continued
        ? 'serial-pill badge rounded-pill bg-success-subtle text-success-emphasis me-1'
        : 'serial-pill small text-muted me-1';
    serial.textContent = (saved.continued ? 'Continued · ' : '') + 'No. ' + saved.sr_no;
    addedRow.querySelector('.medicine-name').prepend(serial);
    if (editingRow) editingRow.replaceWith(addedRow);
    else document.getElementById('medicineList').append(addedRow);
    reindexDeductRows();
    document.getElementById('emptyMessage').style.display = 'none';
    currentPage = Math.max(1, Math.ceil(document.getElementById('medicineList').children.length / rowsPerPage));
    updateCounts();

    // Show success toast
    showToast(`${escapeHtml([selectedMedicineName, selectedMedicinePower].join(" ").trim())} added successfully!`, 'success', 2000);

    if (close) {
        const modalEl = document.getElementById('medicineModal');
        const modal = bootstrap.Modal.getInstance(modalEl) || bootstrap.Modal.getOrCreateInstance(modalEl);
        modal.hide();
        resetModalForm();
    } else {
        resetModalForm();
        if (mix) {
            setMixMode(true);
            showMix();
        } else document.getElementById('modalSearchInput').focus();
    }
}

function removeMedicineRow(btn) {
    return deletePrescriptionRows([btn.closest('tr')]);
}

async function deletePrescriptionRows(rows) {
    if (!await persistRows('delete', rows)) return;
    rows.forEach(row => row.remove());
    reindexDeductRows();
    updateCounts();
    updatePrescriptionBulkDeleteBtn();
    if (!document.getElementById('medicineList').children.length) {
        document.getElementById('emptyMessage').style.display = 'block';
    }
}

function reindexDeductRows() {
    document.querySelectorAll('#medicineList > tr').forEach((row, index) => {
        const checkbox = row.querySelector('input[name="should_deduct[]"]');
        if (checkbox) checkbox.value = String(index);
    });
}

function updateDeductCount() {
    updateCounts();
}

const rowsPerPage = 5;
let currentPage = 1;

function getMedicineRows() {
    return Array.from(document.querySelectorAll('#medicineList > tr'));
}

function renderPagination(totalPages) {
    const container = document.getElementById('paginationControls');
    const items = getMedicineRows();
    if (!container) return;
    if (items.length <= rowsPerPage) {
        container.innerHTML = '';
        return;
    }

    const prevDisabled = currentPage === 1 ? ' disabled' : '';
    const nextDisabled = currentPage === totalPages ? ' disabled' : '';

    const pages = Array.from({ length: totalPages }, (_, index) => {
        const page = index + 1;
        const active = page === currentPage ? ' active' : '';
        return `<li class="page-item${active}"><button type="button" class="page-link" onclick="changePage(${page})">${page}</button></li>`;
    }).join('');

    container.innerHTML = `
                <li class="page-item${prevDisabled}"><button type="button" class="page-link" onclick="changePage(${currentPage - 1})">Previous</button></li>
                ${pages}
                <li class="page-item${nextDisabled}"><button type="button" class="page-link" onclick="changePage(${currentPage + 1})">Next</button></li>
            `;
}

function showPage(page) {
    const rows = getMedicineRows();
    const totalPages = Math.max(1, Math.ceil(rows.length / rowsPerPage));
    currentPage = Math.min(Math.max(page, 1), totalPages);

    rows.forEach((row, index) => {
        const start = (currentPage - 1) * rowsPerPage;
        const end = currentPage * rowsPerPage;
        row.style.display = index >= start && index < end ? '' : 'none';
    });

    const emptyMessage = document.getElementById('emptyMessage');
    if (emptyMessage) emptyMessage.style.display = rows.length ? 'none' : 'block';

    const paginationInfo = document.getElementById('paginationInfo');
    if (paginationInfo) paginationInfo.textContent = rows.length;

    const paginationPlural = document.getElementById('paginationPlural');
    if (paginationPlural) paginationPlural.textContent = rows.length === 1 ? '' : 's';

    renderPagination(totalPages);
}

function changePage(page) {
    showPage(page);
}

function updateCounts() {
    const totalRows = document.getElementById('medicineList').children.length;
    const deductCount = document.querySelectorAll('input[name="should_deduct[]"]:checked').length;
    const listCount = document.getElementById('prescriptionListCount');
    const mixes = document.querySelectorAll('#medicineList .mix-pill').length;
    const mixCount = mixes ? ` · ${mixes} mix${mixes === 1 ? '' : 'es'}` : '';
    if (listCount) listCount.textContent = `${totalRows} item${totalRows === 1 ? '' : 's'}${mixCount}`;
    document.querySelectorAll('#medicineList > tr').forEach(row => {
        row.querySelector('.stock-status').hidden = row.querySelector('.toggle-input').checked;
    });
    document.getElementById('medicineCount').textContent = totalRows;
    const deductEl = document.getElementById('deductCount');
    if (deductEl) deductEl.textContent = deductCount;
    showPage(currentPage);
}

// Bulk Delete for Prescriptions
function updatePrescriptionBulkDeleteBtn() {
    const checkboxes = document.querySelectorAll('.prescription-checkbox:checked');
    const btn = document.getElementById('bulkDeletePrescriptionBtn');
    if (!btn) return;
    if (checkboxes.length > 0) {
        btn.classList.remove('d-none');
    } else {
        btn.classList.add('d-none');
    }
    
    const allCheckboxes = document.querySelectorAll('.prescription-checkbox');
    const selectAll = document.getElementById('selectAllPrescriptions');
    if (selectAll) {
        selectAll.checked = allCheckboxes.length > 0 && allCheckboxes.length === checkboxes.length;
    }
}

function toggleAllPrescriptions(source) {
    const isChecked = source.checked;
    document.querySelectorAll('.prescription-checkbox').forEach(cb => {
        // Only select rows that are currently visible
        if (cb.closest('tr').style.display !== 'none') {
            cb.checked = isChecked;
        }
    });
    updatePrescriptionBulkDeleteBtn();
}

function bulkRemoveMedicineRows() {
    const checkboxes = document.querySelectorAll('.prescription-checkbox:checked');
    if (checkboxes.length === 0) return;
    
    Swal.fire({
        title: 'Remove selected medicines?',
        text: "These medicines will be removed from the current prescription.",
        icon: 'warning',
        showCancelButton: true,
        confirmButtonColor: '#d33',
        cancelButtonColor: '#3085d6',
        confirmButtonText: 'Yes, remove them!'
    }).then(async result => {
        if (result.isConfirmed) {
            await deletePrescriptionRows([...checkboxes].map(cb => cb.closest('tr')));
            document.getElementById('selectAllPrescriptions').checked = false;
        }
    });
}

function updateTherapyCount() {
    const count = document.querySelectorAll('#therapyList .therapy-prescription-row').length;
    const countBadge = document.getElementById('therapyListCount');
    if (countBadge) countBadge.textContent = `${count} ${count === 1 ? 'therapy' : 'therapies'}`;
    const emptyMessage = document.getElementById('therapyEmptyMessage');
    if (emptyMessage) emptyMessage.style.display = count ? 'none' : 'block';
}

function removeTherapyRow(button) {
    const row = button.closest('.therapy-prescription-row');
    if (row.nextElementSibling?.matches('.therapy-notes-editor-row')) row.nextElementSibling.remove();
    row.remove();
    updateTherapyCount();
}

const materialCatalog = JSON.parse(document.getElementById('materialCatalog').textContent);
const materialRows = document.getElementById('materialRows');
const materialChoices = new Map(materialCatalog.map(v => [
    [v.name, v.power, v.pack, '#' + v.id].filter(Boolean).join(' · '), v
]));
let editingTherapy = null;
let originalMaterials = [];

function packLabel(value, variant) {
    const whole = Math.floor(value);
    const fraction = {0.25:'¼', 0.5:'½', 0.75:'¾'}[value - whole];
    const text = fraction ? (whole || '') + fraction : String(value);
    return text + ' ' + (value <= 1 ? variant.pack : variant.plural);
}

function addMaterial(data = {}) {
    const choices = document.getElementById('materialOptions');
    if (!choices.children.length) {
        for (const key of materialChoices.keys()) choices.append(new Option(key, key));
    }
    const card = document.createElement('div');
    card.className = 'border rounded-4 p-3 mb-2';
    card.innerHTML = `
        <div class="d-flex gap-2 align-items-center">
            <input class="form-control" type="search" list="materialOptions" autocomplete="off" required
                placeholder="Search medicines" aria-label="Material medicine">
            <button type="button" class="btn-close" aria-label="Remove material"></button>
        </div>
        <div class="row g-2 mt-1">
            <div class="col-sm-7">
                <label class="form-label small fw-semibold">How many packs?</label>
                <div class="d-flex align-items-center flex-wrap gap-1">
                    <input class="form-control w-25 flex-grow-1" aria-label="Course packs" type="number" min="0.0001" max="999999" step="0.0001" required>
                    ${['¼','½','1','2'].map((text,i) => `<button class="btn btn-sm btn-outline-success px-2" type="button" data-packs="${[0.25,0.5,1,2][i]}">${text}</button>`).join('')}
                </div>
            </div>
            <label class="col-sm-5 small fw-semibold">Material price
                <span class="input-group mt-2"><span class="input-group-text">₹</span>
                <input type="number" class="form-control" min="0" max="999999.99" step="0.01" aria-label="Material price"></span>
            </label>
        </div>
        <div class="d-flex align-items-center flex-wrap justify-content-between gap-2 mt-2">
            <small class="text-muted" data-balance></small>
            <label class="form-check form-switch mb-0 small" title="Deduct stock">
                <input type="checkbox" class="form-check-input"> Deduct stock
            </label>
        </div>
        <small class="text-warning-emphasis" role="status"></small>`;
    const [search, packs, price, deduct] = card.querySelectorAll('input');
    search.value = [...materialChoices].find(([,v]) => v.id === data.id)?.[0] || '';
    packs.value = data.packs || '1';
    price.value = data.price ?? '';
    deduct.checked = data.deduct !== false;
    card.querySelector('.btn-close').onclick = () => { card.remove(); updateTherapyTotal(); };
    card.querySelectorAll('[data-packs]').forEach(btn => btn.onclick = () => {
        packs.value = btn.dataset.packs;
        updateTherapyTotal();
    });
    materialRows.append(card);
    updateTherapyTotal();
    if (!data.id) search.focus();
}

function readMaterials() {
    const entries = [], labels = [];
    let total = 0;
    for (const card of materialRows.children) {
        const [search, packs, price, deduct] = card.querySelectorAll('input');
        const v = materialChoices.get(search.value);
        const duplicate = v && entries.some(item => item.id === v.id);
        search.setCustomValidity(!v ? 'Choose a medicine from the list.' : duplicate ? 'Already included.' : '');
        card.querySelector('.form-label').textContent = 'How many ' + (v?.plural || 'packs') + '?';
        const balance = card.querySelector('[data-balance]');
        const warning = card.querySelector('[role=status]');
        balance.textContent = warning.textContent = price.placeholder = '';
        const count = Number(packs.value);
        card.querySelectorAll('[data-packs]').forEach(b => b.classList.toggle('active', Number(b.dataset.packs) === count));
        if (!v || duplicate || !packs.checkValidity()) continue;
        const prior = originalMaterials.find(item => item.id === v.id);
        const available = (Number(v.available) + Number(prior?.used || 0)) / Number(prior?.size ?? v.size);
        const auto = Math.round(Number(prior?.rate ?? v.price) * 100) * Math.round(count * 10000);
        price.placeholder = (Math.round(auto / 10000) / 100).toFixed(2);
        const cost = Number(price.value || price.placeholder);
        balance.textContent = formatTherapyMoney(cost) + ' · ' + packLabel(Number(available.toFixed(4)), v) + ' available';
        if (deduct.checked && count > available) warning.textContent = 'Not enough stock for this course.';
        entries.push({id:v.id, packs:packs.value, price:price.value, deduct:deduct.checked});
        labels.push('Material: ' + v.name + ' ' + packLabel(count, v));
        total += cost;
    }
    return {entries, labels, total};
}

materialRows.addEventListener('input', updateTherapyTotal);
document.getElementById('addMaterial').addEventListener('click', () => addMaterial());

function editTherapy(button) {
    const row = button.closest('tr');
    editingTherapy = row;
    const read = key => row.querySelector('[name="therapy_' + key + '[]"]').value;
    selectTherapy(read('id'));
    therapySearchInput.readOnly = true;
    document.getElementById('therapyModalTitle').textContent = 'Edit Therapy';
    document.getElementById('addTherapyBtn').textContent = 'Save changes';
    for (const [key, field] of Object.entries({sessions:'Sessions', frequency:'Frequency', start:'Start',
            session_price:'SessionPrice', package_price:'PackagePrice'})) {
        document.getElementById('therapy' + field + 'Input').value = read(key);
    }
    document.getElementById('therapyNotesInput').value = row.nextElementSibling.querySelector('textarea').value;
    packagePriceManuallyEdited = true;
    setBillingType(read('billing_type'));
    courseSchedule.load(getTherapyOption(read('id')), row);
    originalMaterials = JSON.parse(row.dataset.originalMaterials || read('materials'));
    JSON.parse(read('materials')).forEach(addMaterial);
    bootstrap.Modal.getOrCreateInstance(document.getElementById('therapyModal')).show();
}

function getTherapyOption(id) {
    return Array.from(document.querySelectorAll('#therapyOptionsSource option')).find(o => o.value === String(id));
}

let therapyHighlighted = -1;
const therapySearchInput = document.getElementById('therapySearchInput');
const therapyDropdown = document.getElementById('therapyDropdown');
const therapySelect = document.getElementById('therapySelect');
let packagePriceManuallyEdited = false;

function recalculatePackagePrice() {
    if (packagePriceManuallyEdited) return;
    const sessions = Number(document.getElementById('therapySessionsInput')?.value) || 0;
    const sp = Number(document.getElementById('therapySessionPriceInput')?.value) || 0;
    const pkgInput = document.getElementById('therapyPackagePriceInput');
    if (pkgInput) {
        const total = sessions * sp;
        pkgInput.value = total > 0 ? (Number.isInteger(total) ? String(total) : total.toFixed(2)) : (total === 0 ? '0' : '');
    }
}

function renderTherapyDropdown(query) {
    const q = (query || '').toLowerCase();
    const opts = Array.from(document.querySelectorAll('#therapyOptionsSource option')).filter(o => o.value);
    const filtered = opts.filter(o => !q || (o.dataset.name || o.textContent).toLowerCase().includes(q));
    therapyDropdown.innerHTML = filtered.map((o, i) => {
        const price = Number(o.dataset.sessionPrice || 0);
        const hint = price > 0 ? `₹${price.toLocaleString('en-IN', { maximumFractionDigits: 2 })}/session` : '<span style="color:#dc3545;">Rate not set</span>';
        return `<button type="button" class="list-group-item list-group-item-action d-flex justify-content-between align-items-center" data-id="${o.value}" data-idx="${i}"><span>${o.dataset.name}</span><small class="text-muted">${o.dataset.duration} min · ${hint}</small></button>`;
    }).join('');
    therapyDropdown.style.display = filtered.length ? 'block' : 'none';
    therapyHighlighted = -1;
}

if (therapySearchInput) {
    therapySearchInput.addEventListener('input', () => {
        renderTherapyDropdown(therapySearchInput.value);
        therapySelect.value = '';
        document.getElementById('therapySummaryChip').style.display = 'none';
        document.getElementById('addTherapyBtn').disabled = true;
        updateTherapyTotal();
    });
    therapySearchInput.addEventListener('focus', () => { if (!editingTherapy) renderTherapyDropdown(therapySearchInput.value); });
    therapySearchInput.addEventListener('keydown', (e) => {
        const items = Array.from(therapyDropdown.querySelectorAll('button'));
        if (e.key === 'ArrowDown') { therapyHighlighted = Math.min(items.length - 1, therapyHighlighted + 1); highlightTherapy(items); e.preventDefault(); }
        else if (e.key === 'ArrowUp') { therapyHighlighted = Math.max(0, therapyHighlighted - 1); highlightTherapy(items); e.preventDefault(); }
        else if (e.key === 'Enter') {
            if (therapyHighlighted >= 0 && items[therapyHighlighted]) items[therapyHighlighted].click();
            e.preventDefault();
        }
    });
    document.addEventListener('click', (e) => {
        if (!therapyDropdown.contains(e.target) && e.target !== therapySearchInput) therapyDropdown.style.display = 'none';
    });
}
function highlightTherapy(items) {
    items.forEach((it, i) => it.classList.toggle('active', i === therapyHighlighted));
}
therapyDropdown?.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-id]');
    if (!btn) return;
    selectTherapy(btn.dataset.id);
    therapyDropdown.style.display = 'none';
});

function selectTherapy(id) {
    const option = getTherapyOption(id);
    if (!option) return;
    therapySelect.value = id;
    therapySearchInput.value = option.dataset.name;
    packagePriceManuallyEdited = false;
    document.getElementById('therapyBillingTypeInput').value = 'per_session';
    document.getElementById('therapySessionsInput').value = '1';
    if (!editingTherapy) courseSchedule.load(option);
    const sp = option.dataset.sessionPrice || '0.00';
    document.getElementById('therapySessionPriceInput').value = sp;
    recalculatePackagePrice();
    // sync segmented toggle
    setBillingType('per_session');
    const chip = document.getElementById('therapySummaryChip');
    chip.style.display = 'block';
    const spNum = Number(sp);
    const rateText = spNum > 0 ? `₹${spNum.toLocaleString('en-IN', { maximumFractionDigits: 2 })} / session` : 'Rate not set';
    chip.querySelector('span').textContent = `${option.dataset.duration} min · ${rateText}`;
    document.getElementById('addTherapyBtn').disabled = false;
    updateTherapyTotal();
}

// segmented billing toggle
function setBillingType(type) {
    document.getElementById('therapyBillingTypeInput').value = type;
    document.querySelectorAll('.billing-toggle-seg').forEach(b => {
        const active = b.dataset.billing === type;
        b.classList.toggle('active', active);
        b.setAttribute('aria-checked', active ? 'true' : 'false');
    });
    document.getElementById('sessionPriceWrap').style.display = type === 'per_session' ? '' : 'none';
    document.getElementById('packagePriceWrap').style.display = type === 'package' ? '' : 'none';
    if (type === 'package' && !packagePriceManuallyEdited) {
        recalculatePackagePrice();
    }
    updateTherapyTotal();
}
document.querySelectorAll('.billing-toggle-seg').forEach(b => b.addEventListener('click', () => setBillingType(b.dataset.billing)));

function updateTherapyTotal() {
    const type = document.getElementById('therapyBillingTypeInput').value;
    const sessions = Number(document.getElementById('therapySessionsInput').value) || 0;
    const sp = Number(document.getElementById('therapySessionPriceInput').value) || 0;
    const pp = Number(document.getElementById('therapyPackagePriceInput').value) || 0;
    const el = document.getElementById('therapyTotalPreview');
    if (type === 'per_session') el.textContent = `${sessions} sessions × ₹${sp} = ₹${sessions * sp}`;
    else el.textContent = `Package: ₹${pp} for ${sessions} sessions`;
    const materials = readMaterials();
    if (materials.entries.length) {
        const fee = type === 'per_session' ? sessions * sp : pp;
        el.textContent += ' + materials ' + formatTherapyMoney(materials.total) + ' · Total ' + formatTherapyMoney(fee + materials.total);
    }
}

document.getElementById('therapySessionsInput')?.addEventListener('input', () => {
    if (!packagePriceManuallyEdited) {
        recalculatePackagePrice();
    }
    updateTherapyTotal();
});

document.getElementById('therapySessionPriceInput')?.addEventListener('input', () => {
    if (!packagePriceManuallyEdited) {
        recalculatePackagePrice();
    }
    updateTherapyTotal();
});

document.getElementById('therapyPackagePriceInput')?.addEventListener('input', () => {
    packagePriceManuallyEdited = true;
    updateTherapyTotal();
});

function formatTherapyMoney(value) {
    return `₹${Number(value || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}`;
}

function updateTherapyPrescriptionRow(row) {
    if (!row) return;
    const billingType = row.querySelector('.therapy-billing-select')?.value || 'per_session';
    const sessions = Number(row.querySelector('.therapy-sessions-input')?.value) || 0;
    const activePrice = row.querySelector(`.therapy-price-option[data-price-type="${billingType}"]`);
    row.dataset.billingType = billingType;
    row.querySelectorAll('.therapy-price-option').forEach(option => {
        option.hidden = option !== activePrice;
    });
    const priceInput = activePrice?.querySelector('.therapy-price-input');
    const price = Number(priceInput?.value) || 0;
    const warning = activePrice?.querySelector('.therapy-price-warning');
    if (warning) warning.hidden = price > 0;

    const amount = row.querySelector('.therapy-amount');
    if (amount) {
        amount.textContent = billingType === 'package'
            ? formatTherapyMoney(price)
            : `${sessions} × ${formatTherapyMoney(price)} = ${formatTherapyMoney(sessions * price)}`;
    }
}

const therapyList = document.getElementById('therapyList');
therapyList?.addEventListener('click', event => {
    const button = event.target.closest('.therapy-notes-toggle');
    if (!button) return;
    const row = button.closest('.therapy-prescription-row');
    const editorRow = row?.nextElementSibling;
    if (!editorRow?.matches('.therapy-notes-editor-row')) return;
    const opening = editorRow.classList.contains('d-none');
    editorRow.classList.toggle('d-none', !opening);
    button.setAttribute('aria-expanded', String(opening));
    if (opening) editorRow.querySelector('.therapy-notes-input')?.focus();
});
therapyList?.addEventListener('input', event => {
    if (!event.target.matches('.therapy-notes-input')) return;
    const row = event.target.closest('.therapy-notes-editor-row')?.previousElementSibling;
    const button = row?.querySelector('.therapy-notes-toggle');
    const note = event.target.value.trim();
    button?.classList.toggle('has-note', Boolean(note));
    if (button) button.title = note || 'Edit notes';
});
therapyList?.addEventListener('input', event => {
    if (event.target.matches('.therapy-sessions-input, .therapy-price-input')) {
        updateTherapyPrescriptionRow(event.target.closest('.therapy-prescription-row'));
    }
});
therapyList?.addEventListener('change', event => {
    if (event.target.matches('.therapy-billing-select')) {
        updateTherapyPrescriptionRow(event.target.closest('.therapy-prescription-row'));
    }
});
document.querySelectorAll('#therapyList .therapy-prescription-row').forEach(updateTherapyPrescriptionRow);

async function addTherapyRow() {
    const therapyId = therapySelect.value;
    const option = getTherapyOption(therapyId);
    if (!therapyId || !option) { showToast('Select a therapy first.', 'warning'); return; }
    const billingType = document.getElementById('therapyBillingTypeInput').value;
    const sessions = Number(document.getElementById('therapySessionsInput').value);
    if (!Number.isInteger(sessions) || sessions < 1 || sessions > 60) { showToast('Therapy sessions must be between 1 and 60.', 'warning'); return; }
    const sessionPrice = document.getElementById('therapySessionPriceInput').value;
    const packagePrice = document.getElementById('therapyPackagePriceInput').value;
    const frequency = document.getElementById('therapyFrequencyInput').value;
    const startDate = document.getElementById('therapyStartInput').value;
    const notes = document.getElementById('therapyNotesInput').value.trim();
    const name = option.dataset.name;
    const duration = document.getElementById('courseDuration').value;
    const materials = readMaterials();
    for (const input of document.querySelectorAll('#therapyModal input')) {
        if (!input.reportValidity()) return;
    }
    if (!await courseSchedule.check()) {
        document.getElementById('courseWarnings').scrollIntoView({block:'nearest'});
        return;
    }
    const row = `
        <tr class="therapy-prescription-row" data-billing-type="${escapeAttr(billingType)}">
            <td data-label="Therapy"><button type="button" class="btn btn-link text-start fw-semibold p-0 text-decoration-none" onclick="editTherapy(this)" title="Edit therapy">${escapeHtml(name)} <i class="bi bi-pencil small"></i></button>
                <input type="hidden" name="therapy_schedule[]" value="${escapeAttr(JSON.stringify(courseSchedule.plan()))}">
                <input type="hidden" name="therapy_materials[]" value="${escapeAttr(JSON.stringify(materials.entries))}">
                <div class="material-lines">${materials.labels.map(label => `<small class="d-block text-muted">${escapeHtml(label)}</small>`).join('')}</div>
                <small class="text-muted">${escapeHtml(duration)} min</small><input type="hidden" name="therapy_id[]" value="${escapeAttr(therapyId)}"><input type="hidden" name="therapy_item_id[]" value=""></td>
            <td data-label="Billing"><select class="form-select form-select-sm therapy-billing-select" name="therapy_billing_type[]"><option value="per_session" ${billingType === 'per_session' ? 'selected' : ''}>Per session</option><option value="package" ${billingType === 'package' ? 'selected' : ''}>Package</option></select></td>
            <td data-label="Sessions"><input class="form-control form-control-sm therapy-sessions-input" type="number" name="therapy_sessions[]" value="${sessions}" min="1" max="60" required></td>
            <td data-label="Price">
                <div class="therapy-price-option" data-price-type="per_session" ${billingType === 'package' ? 'hidden' : ''}><input class="form-control form-control-sm therapy-price-input" type="number" name="therapy_session_price[]" value="${escapeAttr(sessionPrice || '0')}" min="0" step="0.01"><small class="therapy-price-helper">per session</small><small class="therapy-price-warning" hidden>Price not set</small></div>
                <div class="therapy-price-option" data-price-type="package" ${billingType !== 'package' ? 'hidden' : ''}><input class="form-control form-control-sm therapy-price-input" type="number" name="therapy_package_price[]" value="${escapeAttr(packagePrice)}" min="0" step="0.01"><small class="therapy-price-helper">Package · one-time</small><small class="therapy-price-warning" hidden>Price not set</small></div>
            </td>
            <td data-label="Amount" class="therapy-amount-cell"><strong class="therapy-amount"></strong></td>
            <td data-label="Frequency"><select class="form-select form-select-sm" name="therapy_frequency[]"><option value="daily" ${frequency === 'daily' ? 'selected' : ''}>Daily</option><option value="alternate" ${frequency === 'alternate' ? 'selected' : ''}>Alternate days</option><option value="twice_week" ${frequency === 'twice_week' ? 'selected' : ''}>Twice a week</option><option value="weekly" ${frequency === 'weekly' ? 'selected' : ''}>Weekly</option></select></td>
            <td data-label="Start date"><input class="form-control form-control-sm therapy-start-input" type="date" name="therapy_start[]" value="${escapeAttr(startDate)}"></td>
            <td data-label="Notes"><button type="button" class="btn btn-sm btn-outline-secondary therapy-notes-toggle${notes ? ' has-note' : ''}" title="${escapeAttr(notes || 'Edit notes')}" aria-label="Edit notes" aria-expanded="false"><i class="bi bi-pencil-square"></i></button></td>
            <td data-label="Progress"><span class="small text-muted">0/${sessions}</span><div class="progress therapy-progress"><div class="progress-bar" style="width:0%;background:#117A15"></div></div></td>
            <td data-label="Action" class="text-end"><button type="button" class="btn-act btn-act-delete" title="Delete" aria-label="Delete therapy" onclick="removeTherapyRow(this)"><i class="bi bi-trash"></i></button></td>
        </tr>`;
    document.getElementById('therapyList').insertAdjacentHTML('beforeend', row);
    document.getElementById('therapyList').insertAdjacentHTML('beforeend', `<tr class="therapy-notes-editor-row d-none"><td colspan="10"><textarea class="form-control form-control-sm therapy-notes-input" name="therapy_notes[]" aria-label="Therapy notes">${escapeHtml(notes)}</textarea></td></tr>`);
    const notesRow = therapyList.lastElementChild;
    const saved = notesRow.previousElementSibling;
    // Keep the saved stock credit on the course through multiple edits before submission.
    if (editingTherapy) {
        saved.dataset.originalMaterials = JSON.stringify(originalMaterials);
        saved.querySelector('[name="therapy_item_id[]"]').value = editingTherapy.querySelector('[name="therapy_item_id[]"]').value;
        saved.querySelector('[data-label="Progress"]').replaceWith(editingTherapy.querySelector('[data-label="Progress"]'));
        editingTherapy.nextElementSibling.replaceWith(notesRow);
        editingTherapy.replaceWith(saved);
    }
    courseSchedule.display(saved);
    updateTherapyPrescriptionRow(saved);
    updateTherapyCount();
    resetTherapyModal();
    bootstrap.Modal.getInstance(document.getElementById('therapyModal'))?.hide();
}

function resetTherapyModal() {
    editingTherapy = null;
    originalMaterials = [];
    materialRows.replaceChildren();
    therapySearchInput.readOnly = false;
    document.getElementById('therapyModalTitle').textContent = 'Add Therapy';
    document.getElementById('addTherapyBtn').textContent = 'Add Therapy';
    const modal = document.getElementById('therapyModal');
    if (therapySearchInput) therapySearchInput.value = '';
    therapySelect.value = '';
    packagePriceManuallyEdited = false;
    document.getElementById('therapyBillingTypeInput').value = 'per_session';
    document.getElementById('therapySessionsInput').value = '1';
    document.getElementById('therapySessionPriceInput').value = '0.00';
    document.getElementById('therapyPackagePriceInput').value = '';
    document.getElementById('therapyFrequencyInput').value = 'daily';
    document.getElementById('therapyStartInput').value = modal.dataset.visitDate || '';
    document.getElementById('therapyNotesInput').value = '';
    document.getElementById('therapySummaryChip').style.display = 'none';
    document.getElementById('addTherapyBtn').disabled = true;
    if (therapyDropdown) therapyDropdown.style.display = 'none';
    setBillingType('per_session');
    updateTherapyTotal();
}

document.getElementById('therapyModal')?.addEventListener('hidden.bs.modal', resetTherapyModal);
