(() => {
    const app = document.getElementById('caseFileBuilderApp');
    if (!app) return;

    const visitsDataEl = document.getElementById('caseFileVisitsData');
    const pagesDataEl = document.getElementById('caseFilePagesData');
    if (!visitsDataEl || !pagesDataEl) return;

    const visitsById = JSON.parse(visitsDataEl.textContent || '{}');
    let pagesState = JSON.parse(pagesDataEl.textContent || '[]');

    const saveUrl = app.dataset.saveUrl;
    const csrfInput = document.querySelector('#caseFileCsrfForm input[name="csrfmiddlewaretoken"]');
    const csrfToken = csrfInput ? csrfInput.value : '';

    const pageTabsEl = document.getElementById('cfPageTabs');
    const newPageBtn = document.getElementById('cfNewPageBtn');
    const savePageBtn = document.getElementById('cfSavePageBtn');
    const meterLabel = document.getElementById('cfMeterLabel');
    const activePageInfo = document.getElementById('cfActivePageInfo');
    const meterBar = document.getElementById('cfMeterBar');
    const meterProgress = meterBar ? meterBar.closest('.progress') : null;
    const viewportEl = document.getElementById('cfA4Viewport');
    const scaleBoxEl = document.getElementById('cfA4ScaleBox');
    const sheetEl = document.getElementById('cfA4Sheet');
    const bodyEl = document.getElementById('cfA4Body');
    const visitListEl = document.getElementById('cfVisitList');

    let activePageNumber = Number(app.dataset.activePage || 1);
    if (!pagesState.length) {
        pagesState = [{ page_number: 1, visit_ids: [] }];
        activePageNumber = 1;
    }

    function showToast(icon, title) {
        if (window.Swal && typeof window.Swal.fire === 'function') {
            window.Swal.fire({
                toast: true,
                position: 'top-end',
                icon,
                title,
                showConfirmButton: false,
                timer: 3000,
                timerProgressBar: true,
            });
        } else {
            window.alert(title);
        }
    }

    function getPageObj(pageNumber) {
        return pagesState.find(p => Number(p.page_number) === Number(pageNumber));
    }

    function getVisitOwnerPage(visitId) {
        const idNum = Number(visitId);
        const owner = pagesState.find(p => (p.visit_ids || []).map(Number).includes(idNum));
        return owner ? Number(owner.page_number) : null;
    }

    function sortVisitIdsOldestFirst(visitIds) {
        return [...visitIds]
            .map(Number)
            .sort((a, b) => {
                const va = visitsById[String(a)];
                const vb = visitsById[String(b)];
                return (va ? va.visit_no : 0) - (vb ? vb.visit_no : 0);
            });
    }

    const printPage = document.getElementById('cfPrintPage');
    const printAll = document.getElementById('cfPrintAll');
    const pageLabel = sheetEl.querySelector('.cf-page-label');

    function updatePrintControls() {
        const page = getPageObj(activePageNumber);
        const dirty = pagesState.some(p => p.dirty);
        const overflow = pagesState.some(p => p.overflow);
        const warning = 'Move visits off overflowing pages before printing.';
        printPage.disabled = !page?.print_url || page.dirty || page.overflow;
        printAll.disabled = dirty || overflow || !pagesState.some(p => p.print_url);
        printPage.title = page?.overflow ? warning : page?.dirty ? 'Save changes before printing' : '';
        printAll.title = overflow ? warning : dirty ? 'Save changes before printing' : '';
        const count = pagesState.filter(p => p.print_url || p.visit_ids.length).length;
        pageLabel.textContent = count ? `Case File ${pageLabel.dataset.case} · Page ${activePageNumber} of ${count}` : '';
    }

    printPage.addEventListener('click', () => window.open(getPageObj(activePageNumber).print_url, '_blank', 'noopener'));
    printAll.addEventListener('click', () => window.open(printAll.dataset.url, '_blank', 'noopener'));
    if ('BroadcastChannel' in window) {
        const channel = new BroadcastChannel('case-file-' + app.dataset.patient);
        channel.onmessage = ({data}) => {
            for (const number of data.numbers) {
                const page = getPageObj(number);
                if (page) Object.assign(page, {badge: data.badge, changed: false});
            }
            renderPageTabs();
        };
    }

    function scalePreview() {
        if (!viewportEl || !scaleBoxEl || !sheetEl) return;
        const availWidth = Math.max(viewportEl.clientWidth - 24, 200);
        const sheetWidth = sheetEl.offsetWidth || 794;
        const sheetHeight = sheetEl.offsetHeight || 1123;
        const scale = Math.min(1, availWidth / sheetWidth);
        sheetEl.style.transform = `scale(${scale})`;
        scaleBoxEl.style.width = `${Math.round(sheetWidth * scale)}px`;
        scaleBoxEl.style.height = `${Math.round(sheetHeight * scale)}px`;
    }

    // Measuring both rectangles in the same scaled preview avoids rounding
    // box heights and includes all inter-box margins.
    function usedFraction() {
        const first = bodyEl.querySelector('.cf-box');
        if (!first) return 0;
        const height = bodyEl.lastElementChild.getBoundingClientRect().bottom - first.getBoundingClientRect().top;
        return height / bodyEl.getBoundingClientRect().height;
    }

    function measurePages() {
        for (const page of pagesState) {
            renderPreview(page.visit_ids);
            page.overflow = usedFraction() > 1;
        }
        switchToPage(activePageNumber);
    }

    function renderPreview(visitIds) {
        const sortedIds = sortVisitIdsOldestFirst(visitIds);
        bodyEl.replaceChildren();
        if (!sortedIds.length) {
            const empty = document.createElement('div');
            empty.className = 'cf-a4-empty';
            const span = document.createElement('span');
            span.textContent = 'Select completed visits on the left to preview them on this A4 page.';
            empty.appendChild(span);
            bodyEl.appendChild(empty);
            return;
        }
        sortedIds.forEach(vid => {
            const visit = visitsById[String(vid)];
            if (visit) bodyEl.appendChild(document.getElementById(`cfBox${vid}`).content.cloneNode(true));
        });
    }

    function updateMeterAndFitHints() {
        const fraction = usedFraction();
        const overflow = fraction > 1;
        const pct = Math.min(100, Math.round(fraction * 100));
        bodyEl.classList.toggle('is-overflowing', overflow);
        bodyEl.scrollTop = 0;
        if (meterLabel) {
            meterLabel.classList.toggle('cf-overflow-text', overflow);
            meterLabel.textContent = overflow
                ? `Page ${Math.ceil(fraction * 100)}% used — scroll to review and move visits to another page.`
                : `Page ${pct}% used`;
        }
        if (activePageInfo) activePageInfo.textContent = `Page ${activePageNumber}`;
        if (meterBar) {
            meterBar.style.width = `${pct}%`;
            meterBar.classList.toggle('is-high', pct >= 85);
        }
        if (meterProgress) meterProgress.setAttribute('aria-valuenow', String(pct));

        if (!visitListEl) return;
        const currentPage = getPageObj(activePageNumber);
        const currentIds = new Set((currentPage ? currentPage.visit_ids : []).map(Number));

        visitListEl.querySelectorAll('.cf-visit-card').forEach(card => {
            const vid = Number(card.dataset.visitId);
            const hintEl = card.querySelector('.cf-wont-fit-hint');
            if (!hintEl) return;

            const ownerPage = getVisitOwnerPage(vid);
            if (currentIds.has(vid) || (ownerPage !== null && ownerPage !== activePageNumber)) {
                hintEl.hidden = true;
                return;
            }

            const visit = visitsById[String(vid)];
            if (!visit) {
                hintEl.hidden = true;
                return;
            }

            // Temporarily test-render candidate visit in preview order to check exact overflow.
            const testIds = [...currentIds, vid];
            renderPreview(testIds);
            const fits = usedFraction() <= 1;
            hintEl.hidden = fits;
        });

        // Restore actual current page preview after probing.
        renderPreview([...currentIds]);
    }

    function renderVisitCards() {
        if (!visitListEl) return;
        visitListEl.querySelectorAll('.cf-visit-card').forEach(card => {
            const vid = Number(card.dataset.visitId);
            const ownerPage = getVisitOwnerPage(vid);
            const checkbox = card.querySelector('.cf-visit-checkbox');
            const badge = card.querySelector('.cf-visit-page-badge');

            const isOnCurrent = ownerPage === activePageNumber;
            const isOnOther = ownerPage !== null && ownerPage !== activePageNumber;

            card.classList.toggle('is-selected', isOnCurrent);
            card.classList.toggle('is-other-page', isOnOther);
            card.dataset.pageNumber = ownerPage !== null ? String(ownerPage) : '';

            if (checkbox) {
                checkbox.checked = isOnCurrent;
                checkbox.disabled = isOnOther;
            }
            if (badge) {
                if (isOnOther) {
                    badge.textContent = `On Page ${ownerPage}`;
                    badge.hidden = false;
                } else {
                    badge.hidden = true;
                }
            }
        });
    }

    function renderPageTabs() {
        updatePrintControls();
        if (!pageTabsEl || !newPageBtn) return;
        pageTabsEl.querySelectorAll('.cf-page-tab:not(#cfNewPageBtn)').forEach(btn => btn.remove());

        const sortedPages = [...pagesState].sort((a, b) => Number(a.page_number) - Number(b.page_number));
        sortedPages.forEach(p => {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = `cf-page-tab${Number(p.page_number) === activePageNumber ? ' active' : ''}`;
            btn.dataset.pageNumber = String(p.page_number);
            btn.textContent = `Page ${p.page_number}`;
            if (p.badge) {
                const badge = document.createElement('span');
                badge.className = 'cf-print-badge';
                badge.classList.toggle('changed', p.changed);
                badge.textContent = p.badge;
                btn.appendChild(badge);
            }
            if (p.overflow) {
                const warning = document.createElement('span');
                warning.className = 'cf-overflow-badge';
                warning.textContent = '⚠ Page overflow';
                btn.appendChild(warning);
            }
            pageTabsEl.insertBefore(btn, newPageBtn);
        });
    }

    function switchToPage(pageNumber) {
        activePageNumber = Number(pageNumber);
        app.dataset.activePage = String(activePageNumber);
        renderPageTabs();
        renderVisitCards();
        const pageObj = getPageObj(activePageNumber);
        renderPreview(pageObj ? pageObj.visit_ids : []);
        updateMeterAndFitHints();
    }

    if (pageTabsEl) {
        pageTabsEl.addEventListener('click', event => {
            const tab = event.target.closest('.cf-page-tab');
            if (!tab) return;
            if (tab.id === 'cfNewPageBtn') {
                const maxNum = pagesState.reduce((m, p) => Math.max(m, Number(p.page_number)), 0);
                const nextNum = maxNum + 1;
                pagesState.push({ page_number: nextNum, visit_ids: [] });
                switchToPage(nextNum);
                return;
            }
            const pageNum = Number(tab.dataset.pageNumber);
            if (pageNum && pageNum !== activePageNumber) {
                switchToPage(pageNum);
            }
        });
    }

    if (visitListEl) {
        visitListEl.addEventListener('change', event => {
            const checkbox = event.target.closest('.cf-visit-checkbox');
            if (!checkbox) return;

            const vid = Number(checkbox.value);
            let pageObj = getPageObj(activePageNumber);
            if (!pageObj) {
                pageObj = { page_number: activePageNumber, visit_ids: [] };
                pagesState.push(pageObj);
            }

            if (checkbox.checked) {
                const nextIds = [...pageObj.visit_ids.map(Number), vid];
                renderPreview(nextIds);
                if (usedFraction() > 1) {
                    checkbox.checked = false;
                    renderPreview(pageObj.visit_ids);
                    showToast('error', `Not enough space on Page ${activePageNumber} \u2013 use a new page`);
                    return;
                }
                pageObj.visit_ids = sortVisitIdsOldestFirst(nextIds);
            } else {
                pageObj.visit_ids = pageObj.visit_ids.map(Number).filter(id => id !== vid);
                renderPreview(pageObj.visit_ids);
            }

            pageObj.dirty = true;
            pageObj.overflow = usedFraction() > 1;
            renderPageTabs();
            renderVisitCards();
            updateMeterAndFitHints();
        });
    }

    if (savePageBtn) {
        savePageBtn.addEventListener('click', async () => {
            const pageObj = getPageObj(activePageNumber);
            const visitIds = pageObj ? pageObj.visit_ids.map(Number) : [];
            savePageBtn.disabled = true;

            try {
                const response = await fetch(saveUrl, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrfToken,
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({
                        page_number: activePageNumber,
                        visit_ids: visitIds,
                    }),
                });
                const data = await response.json();
                if (!response.ok || !data.success) {
                    showToast('error', data.error || 'Could not save page.');
                    return;
                }

                pagesState = data.pages && data.pages.length
                    ? data.pages
                    : [{ page_number: 1, visit_ids: [] }];
                activePageNumber = Number(data.active_page_number || pagesState[0].page_number);
                measurePages();
                showToast('success', data.deleted ? 'Empty page removed.' : `Page ${activePageNumber} saved.`);
            } catch (_err) {
                showToast('error', 'Network error while saving page.');
            } finally {
                savePageBtn.disabled = false;
            }
        });
    }

    window.addEventListener('resize', scalePreview);
    scalePreview();
    measurePages();
    document.fonts.ready.then(measurePages);
})();
