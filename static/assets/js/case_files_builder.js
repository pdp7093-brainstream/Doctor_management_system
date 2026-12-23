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

    const snapshot = () => new Map(pagesState.map(page => [page.page_number, [...page.visit_ids]]));
    const nextPageNumber = () => Math.max(...pagesState.map(page => page.page_number)) + 1;
    let savedIds = snapshot();
    let saving = false;

    let filter = 'all';
    const visitCards = [...visitListEl.querySelectorAll('.cf-visit-card')];
    const filterButtons = app.querySelectorAll('[data-filter]');
    const saveBar = document.getElementById('cfSaveBar');

    function updateFilters() {
        const counts = {all: visitCards.length, current: 0, free: 0};
        for (const card of visitCards) {
            const group = card.classList.contains('is-selected') ? 'current'
                : card.classList.contains('is-other-page') ? 'other' : 'free';
            if (group !== 'other') counts[group]++;
            card.hidden = filter !== 'all' && filter !== group;
            if (card.hidden) card.querySelector('details').open = false;
        }
        for (const button of filterButtons) {
            button.setAttribute('aria-pressed', button.dataset.filter === filter);
            button.querySelector('span').textContent = counts[button.dataset.filter];
        }
        const empty = document.getElementById('cfNoVisits');
        empty.hidden = counts[filter] > 0;
        empty.textContent = !counts.all ? 'No completed visits yet.' : filter === 'current'
            ? 'No visits on this page yet.' : 'All visits are on a page.';
    }

    filterButtons.forEach(button => button.addEventListener('click', () => {
        filter = button.dataset.filter;
        updateFilters();
        visitListEl.scrollTop = 0;
    }));

    function setChoice(selector, onChange) {
        const options = app.querySelectorAll(selector);
        options.forEach(option => option.addEventListener('click', () => {
            options.forEach(other => other.setAttribute('aria-pressed', option === other));
            onChange(option);
        }));
    }

    setChoice('[data-pane-choice]', button => {
        app.dataset.pane = button.dataset.paneChoice;
        scalePreview();
    });
    setChoice('[data-zoom]', button => {
        viewportEl.classList.toggle('cf-actual', button.dataset.zoom === 'actual');
        viewportEl.scrollLeft = 0;
    });

    document.getElementById('cfDiscard').addEventListener('click', () => {
        const page = getPageObj(activePageNumber);
        page.visit_ids = [...(savedIds.get(activePageNumber) || [])];
        page.dirty = false;
        measurePages();
    });

    // Keep the menu inside the scrolling timeline, even on its final row.
    visitListEl.addEventListener('toggle', event => {
        const menu = event.target;
        if (!menu.matches('.cf-more') || !menu.open) return;
        const space = visitListEl.getBoundingClientRect().bottom - menu.getBoundingClientRect().bottom;
        menu.classList.toggle('cf-up', space < menu.querySelector('.cf-menu').offsetHeight + 8
            && menu.getBoundingClientRect().top - visitListEl.getBoundingClientRect().top > 150);
        menu.querySelector('.cf-menu').scrollIntoView({block: 'nearest'});
    }, true);
    document.addEventListener('click', event => {
        const open = visitListEl.querySelector('.cf-more[open]');
        if (open && (!open.contains(event.target) || event.target.closest('a'))) open.open = false;
    });
    visitListEl.addEventListener('keydown', event => {
        const menu = event.target.closest('.cf-more[open]');
        if (menu && event.key === 'Escape') {
            menu.open = false;
            menu.querySelector('summary').focus();
        }
    });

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
        printPage.title = page?.overflow ? warning : page?.dirty ? 'Save changes before printing' : 'Print page';
        printAll.title = overflow ? warning : dirty ? 'Save changes before printing' : '';
        const count = Math.max(0, ...pagesState.filter(p => p.print_url || p.visit_ids.length).map(p => p.page_number));
        const pageCount = pagesState.filter(p => p.print_url || p.visit_ids.length).length;
        document.getElementById('cfPageCount').textContent = pageCount + (pageCount === 1 ? ' page' : ' pages');
        saveBar.hidden = !page?.dirty;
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
            span.textContent = 'Select visits to preview them on this A4 page.';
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
        savePageBtn.disabled = saving || overflow;
        document.getElementById('cfOverflowWarning').hidden = !overflow;
        if (overflow) {
            const limit = bodyEl.firstElementChild.getBoundingClientRect().top + bodyEl.getBoundingClientRect().height;
            const labels = Array.from(bodyEl.querySelectorAll('.cf-box'))
                .filter(box => box.getBoundingClientRect().bottom > limit)
                .map(box => `Visit ${visitsById[box.dataset.visitId].visit_no}`);
            document.getElementById('cfOverflowVisits').textContent = 'Visits outside the page: ' + labels.join(', ');
        }
        bodyEl.classList.toggle('is-overflowing', overflow);
        bodyEl.scrollTop = 0;
        if (meterLabel) {
            meterLabel.classList.toggle('cf-overflow-text', overflow);
            const boxes = bodyEl.querySelectorAll('.cf-box').length;
            const room = fraction > 0 ? Math.floor((1 - fraction) * boxes / fraction) : 0;
            const estimate = room > 0 ? ` · room for ~${room} more visit${room === 1 ? '' : 's'}` : '';
            meterLabel.textContent = overflow
                ? `${Math.ceil(fraction * 100)}% used · over capacity`
                : `${pct}% used${estimate}`;
        }
        if (activePageInfo) activePageInfo.textContent = `Page ${activePageNumber}`;
        if (meterBar) {
            meterBar.style.width = `${pct}%`;
            meterBar.classList.toggle('is-high', fraction > 0.85);
            meterBar.classList.toggle('is-over', overflow);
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
            // An unticked visit stays reserved until its removal is saved.
            const reserved = pagesState.find(page => savedIds.get(page.page_number)?.includes(vid));
            const otherNumber = ownerPage ?? reserved?.page_number;
            const isOnOther = otherNumber != null && otherNumber !== activePageNumber;
            const move = card.querySelector('.cf-move');
            move.hidden = !isOnCurrent;
            if (isOnCurrent) {
                const choices = pagesState.map(p => p.page_number)
                    .filter(n => n !== activePageNumber).sort((a, b) => a - b);
                move.replaceChildren(new Option('Move to…', ''),
                    ...choices.map(n => new Option(`Page ${n}`, n)), new Option('New page', 'new'));
            }

            card.classList.toggle('is-selected', isOnCurrent);
            card.classList.toggle('is-other-page', isOnOther);
            card.dataset.pageNumber = ownerPage !== null ? String(ownerPage) : '';

            if (checkbox) {
                checkbox.checked = isOnCurrent;
                checkbox.disabled = isOnOther;
            }
            if (badge) {
                if (isOnOther) {
                    badge.textContent = `Page ${otherNumber}`;
                    badge.hidden = false;
                } else {
                    badge.hidden = true;
                }
            }
        });
        updateFilters();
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
            btn.setAttribute('aria-pressed', Number(p.page_number) === activePageNumber);
            if (p.dirty) btn.classList.add('cf-draft');
            btn.textContent = `Page ${p.page_number}`;
            if (p.badge) {
                const badge = document.createElement('span');
                badge.className = 'cf-print-badge';
                badge.classList.toggle('changed', p.changed);
                badge.title = p.badge;
                badge.setAttribute('aria-label', p.badge);
                badge.setAttribute('role', 'img');
                btn.title = p.badge;
                btn.appendChild(badge);
            }
            if (p.overflow) {
                const warning = document.createElement('span');
                warning.className = 'cf-overflow-badge';
                warning.textContent = '!';
                warning.title = 'Page overflow';
                warning.setAttribute('aria-label', 'Page overflow');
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
                const nextNum = nextPageNumber();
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
            if (event.target.matches('.cf-move')) {
                const destination = event.target.value;
                event.target.closest('details').open = false;
                event.target.value = '';
                if (destination) moveVisit(Number(event.target.closest('.cf-visit-card').dataset.visitId), destination);
                return;
            }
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

            const original = savedIds.get(activePageNumber) || [];
            pageObj.dirty = original.length !== pageObj.visit_ids.length || original.some(id => !pageObj.visit_ids.includes(id));
            pageObj.overflow = usedFraction() > 1;
            renderPageTabs();
            renderVisitCards();
            updateMeterAndFitHints();
        });
    }

    function mergeSavedPages(data, movedId) {
        const source = activePageNumber;
        const target = data.active_page_number;
        const before = pagesState;
        pagesState = data.pages;
        savedIds = snapshot();
        // A move persists only that visit. Keep other edits and unsaved tabs intact.
        for (const draft of before) {
            const number = draft.page_number;
            if (!movedId && number === source) continue;
            let ids = draft.visit_ids;
            if (movedId && number === source) ids = ids.filter(id => id !== movedId);
            if (movedId && number === target) ids = sortVisitIdsOldestFirst([...ids, movedId]);
            let page = getPageObj(number);
            if (!page && !ids.length && number === source) continue;
            if (!draft.dirty && draft.print_url) continue;
            if (!page) {
                page = {page_number: number};
                pagesState.push(page);
            }
            page.visit_ids = ids;
            const stored = savedIds.get(number) || [];
            page.dirty = ids.length !== stored.length || ids.some(id => !stored.includes(id));
        }
        if (!pagesState.length) pagesState.push({page_number: 1, visit_ids: []});
        activePageNumber = (getPageObj(source) || getPageObj(target) || pagesState[0]).page_number;
        measurePages();
    }

    async function persist(payload) {
        if (saving) return;
        saving = true;
        app.inert = true;
        savePageBtn.disabled = true;
        try {
            const response = await fetch(saveUrl, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken,
                    'X-Requested-With': 'XMLHttpRequest',
                },
                body: JSON.stringify(payload),
            });
            const data = await response.json();
            if (!response.ok || !data.success) {
                showToast('error', data.error || 'Could not save page.');
                return;
            }
            mergeSavedPages(data, payload.move_visit_id);
            const message = payload.move_visit_id ? `Visit moved to Page ${data.active_page_number}.`
                : data.deleted ? 'Empty page removed.' : `Page ${activePageNumber} saved.`;
            showToast('success', message);
        } catch (_err) {
            showToast('error', 'Network error while saving page.');
        } finally {
            saving = false;
            app.inert = false;
            savePageBtn.disabled = getPageObj(activePageNumber).overflow;
        }
    }

    function moveVisit(vid, destination) {
        const number = destination === 'new' ? nextPageNumber() : Number(destination);
        const ids = [...(savedIds.get(number) || []), vid];
        renderPreview(ids);
        const fraction = usedFraction();
        const target = getPageObj(number);
        let fits = fraction <= 1;
        if (fits && target?.dirty) {
            renderPreview([...target.visit_ids, vid]);
            fits = usedFraction() <= 1;
        }
        renderPreview(getPageObj(activePageNumber).visit_ids);
        if (!fits) {
            showToast('error', `Not enough space on Page ${number}`);
            return;
        }
        persist({
            page_number: number, visit_ids: ids, used_fraction: fraction,
            move_from: activePageNumber, move_visit_id: vid,
        });
    }

    savePageBtn.addEventListener('click', () => {
        const page = getPageObj(activePageNumber);
        const fraction = usedFraction();
        if (fraction > 1) {
            measurePages();
            return;
        }
        persist({page_number: activePageNumber, visit_ids: page.visit_ids, used_fraction: fraction});
    });

    window.addEventListener('resize', scalePreview);
    scalePreview();
    measurePages();
    document.fonts.ready.then(measurePages);
})();
