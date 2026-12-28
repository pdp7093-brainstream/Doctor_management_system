(() => {
    const form = document.querySelector('.cf-print-tools');
    const button = form.querySelector('button');
    const status = form.querySelector('output');
    document.getElementById('cfPaper').addEventListener('change', event => {
        document.body.classList.toggle('cf-paper', event.target.checked);
    });

    function measureHeights() {
        const heights = {};
        for (const sheet of document.querySelectorAll('.cf-a4-sheet')) {
            const pageBounds = sheet.getBoundingClientRect();
            const mmPerPixel = 297 / pageBounds.height;
            for (const entry of sheet.querySelectorAll('.cf-print-entry')) {
                heights[entry.dataset.visitId] = +(entry.getBoundingClientRect().height * mmPerPixel).toFixed(3);
            }
        }
        return heights;
    }

    function broadcast(result) {
        if ('BroadcastChannel' in window) {
            const channel = new BroadcastChannel('case-file-' + form.dataset.patient);
            channel.postMessage(result);
            channel.close();
        }
    }

    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (button.disabled) return;
        button.disabled = true;
        status.textContent = '';
        try {
            const heights = measureHeights();
            const positions = [...document.querySelectorAll('.cf-a4-sheet')].flatMap(sheet => {
                const body = sheet.querySelector('.cf-a4-body');
                const pageBounds = sheet.getBoundingClientRect();
                const mmPerPixel = 297 / pageBounds.height;
                return [...body.querySelectorAll('.cf-print-entry')].map(entry => ({
                    id: Number(entry.dataset.visitId),
                    page: Number(sheet.dataset.pageNumber),
                    top: (entry.getBoundingClientRect().top - pageBounds.top) * mmPerPixel,
                    bottom: (entry.getBoundingClientRect().bottom - pageBounds.top) * mmPerPixel,
                }));
            });
            const data = new FormData(form);
            data.set('positions', JSON.stringify(positions));
            data.set('heights', JSON.stringify(heights));
            data.set('letterhead', document.getElementById('cfPaper').checked ? '1' : '0');
            data.set('mode', form.dataset.mode);
            const response = await fetch(form.action, {method: 'POST', body: data});
            if (!response.ok) throw new Error();
            const result = await response.json();
            broadcast(result);
            window.print();
        } catch {
            status.textContent = 'Could not record this print. Please retry.';
        } finally {
            button.disabled = false;
        }
    });

    window.addEventListener('load', async () => {
        await document.fonts.ready;
        const layoutEl = document.getElementById('caseFilePrintLayout');
        const serverLayout = layoutEl ? JSON.parse(layoutEl.textContent || 'null') : null;

        if (form.dataset.mode === 'new' && serverLayout) {
            const heights = measureHeights();
            const hasUnprinted = Object.keys(heights).some(id => {
                const row = serverLayout.entries.find(e => String(e.id) === String(id));
                return row && !row.printed;
            });
            if (hasUnprinted) {
                try {
                    const data = new FormData(form);
                    data.set('action', 'measure');
                    data.set('heights', JSON.stringify(heights));
                    const response = await fetch(form.action, {method: 'POST', body: data});
                    if (response.ok) {
                        const result = await response.json();
                        broadcast(result);
                        const wasNewSheet = form.dataset.isNewSheet === '1';
                        const nowFits = Boolean(result.layout?.fits);
                        const key = 'cf-measured-' + window.location.pathname;
                        if (result.changed && wasNewSheet === nowFits && !sessionStorage.getItem(key)) {
                            sessionStorage.setItem(key, '1');
                            window.location.reload();
                            return;
                        }
                        sessionStorage.removeItem(key);
                        // Apply exact server-computed tops for every entry on the current sheet.
                        if (!wasNewSheet && result.layout?.entries) {
                            const byId = new Map(result.layout.entries.map(e => [String(e.id), e]));
                            for (const el of document.querySelectorAll('.cf-print-entry')) {
                                const row = byId.get(el.dataset.visitId);
                                if (row) {
                                    el.style.setProperty('--entry-top', `${row.body_top_mm}mm`);
                                }
                            }
                        }
                        if (!status.textContent) {
                            const original = document.querySelector('.cf-a4-sheet');
                            const label = original?.dataset.printedLabel || '';
                            const sourceNumber = form.dataset.sourcePage || original?.dataset.pageNumber;
                            status.textContent = nowFits
                                ? `Put back the page ${sourceNumber} sheet${label ? ` below ${label}` : ''}.`
                                : 'Use a new blank sheet.';
                        }
                    }
                } catch {
                    // Leave server-rendered state intact if saving heights fails.
                }
            }
            if (!status.textContent) {
                const original = document.querySelector('.cf-a4-sheet');
                const label = original?.dataset.printedLabel || '';
                const sourceNumber = form.dataset.sourcePage || original?.dataset.pageNumber;
                status.textContent = form.dataset.isNewSheet === '1'
                    ? 'Use a new blank sheet.'
                    : `Put back the page ${sourceNumber} sheet${label ? ` below ${label}` : ''}.`;
            }
            button.disabled = false;
            const firstNew = document.querySelector('.cf-print-entry:not(.is-printed)');
            if (firstNew) firstNew.scrollIntoView({behavior: 'smooth', block: 'center'});
            return;
        }

        if (serverLayout && !serverLayout.fits && form.dataset.mode !== 'new') {
            status.textContent = 'A page no longer fits. Move a visit to another page in the builder before printing.';
            return;
        }
        button.disabled = false;
        if (form.hasAttribute('data-auto-print')) form.requestSubmit();
    });
})();
