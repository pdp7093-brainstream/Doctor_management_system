// Measure after fonts load so the screen preview and printed sheets wrap identically.
async function paginateInvoice() {
    await document.fonts.ready;
    let page = document.querySelector('.page');
    const summary = page.querySelector('.summary');
    const signature = page.querySelector('.sign');
    const rows = Array.from(page.querySelectorAll('tbody tr'));
    summary.remove();
    signature.remove();
    page.querySelector('tbody').replaceChildren();
    const blank = page.cloneNode(true);

    function newSheet() {
        const next = blank.cloneNode(true);
        page.after(next);
        page = next;
    }

    function fits(element, boundary) {
        const gap = page.clientWidth * 5 / 210; // 5 mm clear of the footer or signature
        return element.getBoundingClientRect().bottom + gap <= boundary.getBoundingClientRect().top;
    }

    for (const row of rows) {
        page.querySelector('tbody').append(row);
        if (!fits(row, page.querySelector('.ftr'))) {
            newSheet();
            page.querySelector('tbody').append(row);
        }
    }

    page.querySelector('.body').append(summary);
    page.append(signature);
    if (!fits(summary, signature)) {
        newSheet();
        page.querySelector('table').remove();
        page.querySelector('.body').append(summary);
        page.append(signature);
    }
    document.querySelector('.print-btn').disabled = false;
}

paginateInvoice();
