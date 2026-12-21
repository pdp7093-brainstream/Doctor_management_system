const firstSheet = document.querySelector('.rx-page');
const printButton = document.querySelector('.print-btn');

function updateFields() {
    document.body.classList.toggle('rx-paper', document.querySelector('#paper').checked);
    if (!document.querySelector('#weight')) return;
    const weight = document.querySelector('#weight')?.valueAsNumber;
    for (const field of document.querySelectorAll('.rx-weight')) {
        field.textContent = weight > 0 ? weight + ' kg' : '';
    }
    const date = document.querySelector('#next').valueAsDate;
    document.querySelector('#visit-date').textContent = date
        ? date.toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC'})
        : '____________';
}

function paginate() {
    let sheet = firstSheet;
    let body = sheet.querySelector('.rx-body');
    const blocks = Array.from(body.children);
    body.replaceChildren();
    const blank = sheet.cloneNode(true);
    let table;

    function continuePage() {
        sheet.querySelector('.rx-sign').hidden = true;
        sheet = blank.cloneNode(true);
        firstSheet.parentNode.append(sheet);
        body = sheet.querySelector('.rx-body');
        table = null;
    }

    function append(block, source) {
        if (!source) {
            body.append(block);
            return;
        }
        if (!table) {
            table = source.cloneNode(false);
            table.append(source.tHead.cloneNode(true));
            table.createTBody();
            body.append(table);
        }
        table.tBodies[0].append(block);
    }

    function fits() {
        // Only the final sheet needs space for the signature and handwriting.
        const last = body.lastElementChild;
        const limit = last.classList.contains('rx-next')
            ? sheet.querySelector('.rx-sign').getBoundingClientRect().top - body.clientWidth * 10 / 188
            : body.getBoundingClientRect().bottom;
        return last.getBoundingClientRect().bottom <= limit;
    }

    function place(block, source) {
        const hadContent = body.childElementCount > 0;
        append(block, source);
        if (fits()) return;
        if (hadContent) {
            block.remove();
            if (source && !table.tBodies[0].rows.length) table.remove();
            continuePage();
            append(block, source);
        }
        // Free-text notes can exceed an entire sheet. Find the longest fitting prefix.
        while (!fits()) {
            const field = source ? block.cells[0] : block;
            const chars = Array.from(field.textContent);
            let low = 0, high = chars.length;
            while (high - low > 1) {
                const mid = Math.floor((low + high) / 2);
                field.textContent = chars.slice(0, mid).join('');
                if (fits()) low = mid;
                else high = mid;
            }
            if (!low) throw new Error('Prescription block cannot fit on a blank sheet');
            const space = chars.lastIndexOf(' ', low - 1);
            const cut = space > low / 2 ? space + 1 : low;
            field.textContent = chars.slice(0, cut).join('');
            block = block.cloneNode(true);
            (source ? block.cells[0] : block).textContent = chars.slice(cut).join('');
            continuePage();
            append(block, source);
        }
    }

    for (const block of blocks) {
        if (block.tagName === 'TABLE') {
            for (const row of Array.from(block.tBodies[0].rows)) place(row, block);
        } else {
            place(block);
        }
    }
}

const controls = document.querySelector('.rx-controls');
const statusMessage = controls.querySelector('output');

async function saveDetails() {
    if (!statusMessage) return true;
    if (!controls.reportValidity()) return false;
    const changed = [...controls.querySelectorAll('input[name]:not([type=hidden])')]
        .filter(input => input.value !== input.defaultValue);
    if (!changed.length) return true;
    const data = new FormData();
    data.set('csrfmiddlewaretoken', controls.elements.csrfmiddlewaretoken.value);
    for (const input of changed) data.set(input.name, input.value);
    statusMessage.textContent = 'Saving…';
    printButton.disabled = true;
    controls.querySelector('#save-fields').disabled = true;
    for (const input of changed) input.readOnly = true;
    try {
        const response = await fetch(controls.action, {method: 'POST', body: data});
        if (!response.ok || !(await response.json()).saved) throw new Error();
        for (const input of changed) input.defaultValue = data.get(input.name);
        statusMessage.textContent = 'Saved';
        return true;
    } catch {
        statusMessage.textContent = 'Could not save visit details. Please retry.';
        return false;
    } finally {
        for (const input of changed) input.readOnly = false;
        printButton.disabled = false;
        controls.querySelector('#save-fields').disabled = false;
    }
}

controls.addEventListener('input', () => {
    if (statusMessage) statusMessage.textContent = '';
    updateFields();
});
controls.addEventListener('submit', event => {
    event.preventDefault();
    saveDetails();
});
window.addEventListener('beforeprint', updateFields);
printButton.addEventListener('click', async () => {
    if (await saveDetails()) window.print();
});
document.fonts.ready.then(() => {
    paginate();
    updateFields();
    printButton.disabled = false;
});
