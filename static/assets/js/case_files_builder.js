(() => {
    const app = document.getElementById('caseFileBuilderApp');
    if (!app) return;

    const pagesDataEl = document.getElementById('caseFilePagesData');
    let visits = [];
    const visitsById = {};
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
    const sideCaptionEl = document.getElementById('cfSideCaption');

    let activePageNumber = Number(app.dataset.activePage || 1);
    if (!pagesState.length) {
        pagesState = [{ page_number: 1, sheet_number: 1, side: 'front', is_legacy: false, side_label: 'Sheet 1 · Front', visit_ids: [] }];
        activePageNumber = 1;
    }

    const backTopMm = app.dataset.backTop || '12';
    const backBottomMm = app.dataset.backBottom || '285';
    const backSideMm = app.dataset.backSide || '11';
    const backFooterEnabled = app.dataset.backFooter === '1';
    const patientName = app.dataset.patientName || '';

    const isBackPage = page => Boolean(page && page.side === 'back' && !page.is_legacy);
    const pageLabelText = page => {
        if (!page) return '';
        if (page.side_label) return page.side_label;
        if (page.is_legacy) return `Page ${page.page_number}`;
        const sheet = page.sheet_number || Math.floor((Number(page.page_number) + 1) / 2);
        const side = page.side === 'back' ? 'Back' : 'Front';
        return `Sheet ${sheet} · ${side}`;
    };
    const nextPageMeta = (afterPage = null) => {
        const ref = afterPage || [...pagesState].sort((a, b) => Number(a.page_number) - Number(b.page_number)).at(-1);
        if (!ref) return { page_number: 1, sheet_number: 1, side: 'front', is_legacy: false, side_label: 'Sheet 1 · Front' };
        const refNum = Number(ref.page_number);
        const refSheet = Number(ref.sheet_number || Math.floor((refNum + 1) / 2));
        if (!ref.is_legacy && ref.side !== 'back') {
            return { page_number: refNum + 1, sheet_number: refSheet, side: 'back', is_legacy: false, side_label: `Sheet ${refSheet} · Back` };
        }
        return { page_number: refNum + 1, sheet_number: refSheet + 1, side: 'front', is_legacy: false, side_label: `Sheet ${refSheet + 1} · Front` };
    };

    const snapshot = () => new Map(pagesState.map(page => [page.page_number, [...page.visit_ids]]));
    const nextPageNumber = () => nextPageMeta().page_number;
    let savedIds = snapshot();
    let saving = false;

    let filter;
    let limit = 30;
    const search = document.getElementById('cfSearch');
    const groups = document.getElementById('cfGroups');
    const more = document.getElementById('cfMore');
    const rowTemplate = document.getElementById('cfRow');
    const arrange = document.getElementById('cfArrange');
    const arrangeIcon = arrange.querySelector('i');
    const filterButtons = app.querySelectorAll('[data-filter]');
    const saveBar = document.getElementById('cfSaveBar');
    const expanded = new Map();

    function ownership() {
        const owners = new Map();
        // Unticked visits stay reserved until the removal is saved.
        for (const [number, ids] of savedIds) for (const id of ids) owners.set(id, number);
        for (const page of pagesState) for (const id of page.visit_ids) owners.set(id, page.page_number);
        return owners;
    }

    function createCard(visit, owner) {
        const {id, visit_no: number, medicines, diagnosis} = visit;
        const card = rowTemplate.content.firstElementChild.cloneNode(true);
        const current = getPageObj(activePageNumber).visit_ids.includes(id);
        const locked = (getPageObj(activePageNumber).printed_ids || []).includes(id);
        const other = owner != null && owner !== activePageNumber;
        card.dataset.visitId = id;
        card.dataset.visitNo = number;
        card.classList.toggle('is-selected', current);
        card.classList.toggle('is-other-page', other);
        const check = card.querySelector('input');
        check.value = id;
        check.checked = current;
        check.disabled = other || locked;
        check.setAttribute('aria-label', 'Include Visit ' + number);
        card.querySelector('.cf-visit-title').textContent = visit.date_display.slice(0, 6) + ' · Visit ' + number;
        card.querySelector('.cf-visit-meta').textContent = ' · ' + medicines.length + (medicines.length === 1 ? ' med' : ' meds');
        card.querySelector('.cf-dx').textContent = ' · Dx: ' + (diagnosis || '—');
        card.querySelector('label').title = [visit.date_display, diagnosis, ...medicines].filter(Boolean).join(' · ');
        if (current || other) {
            const badge = card.querySelector('.cf-visit-page-badge');
            badge.hidden = false;
            const page = getPageObj(owner);
            badge.textContent = locked ? `Printed · ${page.printed_dates?.[id] || ''}` : (pageLabelText(page) || 'Page ' + owner);
            badge.classList.toggle('cf-printed-pill', locked);
        }
        card.querySelector('summary').setAttribute('aria-label', 'Actions for Visit ' + number);
        const links = card.querySelectorAll('a');
        links[0].href = visit.view_url;
        links[1].href = visit.print_url;
        const move = card.querySelector('.cf-move');
        move.disabled = locked;
        move.setAttribute('aria-label', 'Move Visit ' + number + ' to another page');
        if (current) {
            move.hidden = false;
            const choices = pagesState.filter(p => Number(p.page_number) !== activePageNumber).sort((a, b) => a.page_number - b.page_number);
            const nextMeta = nextPageMeta();
            move.replaceChildren(new Option('Move to…', ''),
                ...choices.map(p => new Option(pageLabelText(p), p.page_number)),
                new Option(`New (${nextMeta.side_label})`, 'new'));
        } else if (!other) {
            fitObserver.observe(card);
        }
        return card;
    }

    function group(parent, key, count, open) {
        const section = document.createElement('details');
        section.className = 'cf-period';
        const heading = document.createElement('summary');
        heading.textContent = key + ' (' + count + ')';
        section.append(heading);
        section.open = search.value.trim() !== '' || (expanded.get(key) ?? open);
        section.addEventListener('toggle', () => {
            if (section.isConnected && !search.value.trim()) expanded.set(key, section.open);
        });
        parent.append(section);
        return section;
    }

    function renderVisitCards() {
        fitObserver.disconnect();
        const owners = ownership();
        const current = new Set(getPageObj(activePageNumber).visit_ids);
        const counts = {all: visits.length, current: current.size, free: 0};
        const query = search.value.trim().toLowerCase();
        const matches = visits.filter(visit => {
            const free = !owners.has(visit.id);
            if (free) counts.free++;
            const available = free || (owners.get(visit.id) === activePageNumber && !current.has(visit.id));
            if (filter === 'free' && !available) return false;
            if (filter === 'current' && !current.has(visit.id)) return false;
            return !query || visit.search.includes(query);
        });
        arrange.disabled = !counts.free;
        counts.free += (savedIds.get(activePageNumber) || []).filter(id => !current.has(id)).length;
        for (const button of filterButtons) {
            button.setAttribute('aria-pressed', button.dataset.filter === filter);
            button.querySelector('span').textContent = counts[button.dataset.filter];
        }
        const empty = document.getElementById('cfNoVisits');
        empty.hidden = matches.length > 0;
        empty.textContent = !counts.all ? 'No completed visits yet.' : query ? 'No matching visits.'
            : filter === 'current' ? 'No visits on this page yet.' : 'All visits are on a page.';
        more.hidden = matches.length <= limit;

        const totals = new Map();
        for (const visit of matches) {
            for (const key of [visit.month, visit.year]) totals.set(key, (totals.get(key) || 0) + 1);
        }
        const fragment = document.createDocumentFragment();
        const sections = new Map();
        for (const visit of matches.slice(0, limit)) {
            const {year, month} = visit;
            let parent = fragment;
            if (year && year < app.dataset.year) {
                if (!sections.has(year)) sections.set(year, group(fragment, year, totals.get(year), false));
                parent = sections.get(year);
            }
            if (!sections.has(month)) sections.set(month, group(parent, month, totals.get(month), true));
            sections.get(month).append(createCard(visit, owners.get(visit.id)));
        }
        groups.replaceChildren(fragment);
    }

    function resetList() {
        limit = 30;
        renderVisitCards();
        visitListEl.scrollTop = 0;
    }
    filterButtons.forEach(button => button.addEventListener('click', () => {
        filter = button.dataset.filter;
        resetList();
    }));
    search.addEventListener('input', resetList);
    more.addEventListener('click', () => {
        limit += 30;
        renderVisitCards();
    });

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
        switchToPage(activePageNumber);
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
        printPage.disabled = saving || !page?.print_url || page.dirty || page.overflow;
        printAll.disabled = saving || dirty || overflow || !pagesState.some(p => p.print_url);
        printPage.title = page?.overflow ? warning : page?.dirty ? 'Save changes before printing' : 'Print page';
        const hasPrinted = (page?.printed_ids || []).length > 0;
        const hasNew = (page?.visit_ids || []).some(id => !(page?.printed_ids || []).includes(id));
        const partial = hasPrinted && hasNew;
        printPage.innerHTML = `<i class="bi bi-printer"></i><span>${partial ? 'Print new entries' : 'Print page'}</span>`;
        printPage.title = partial ? 'Print new entries; reprint the full page from the print view' : printPage.title;
        printAll.title = overflow ? warning : dirty ? 'Save changes before printing' : '';
        const count = Math.max(0, ...pagesState.map(p => Number(p.page_number) || 0));
        const sheetCount = Math.max(0, ...pagesState.map(p => Number(p.sheet_number) || 0));
        const sidesUsed = pagesState.filter(p => p.visit_ids.length || (p.printed_ids || []).length).length;
        document.getElementById('cfPageCount').textContent = `${sheetCount} sheet${sheetCount === 1 ? '' : 's'} · ${sidesUsed} side${sidesUsed === 1 ? '' : 's'} used`;
        const dates = visits.map(visit => visit.date_iso).filter(Boolean).sort();
        const lastDate = dates.at(-1);
        const lastLabel = lastDate ? new Date(`${lastDate}T00:00:00`).toLocaleDateString('en-GB', {day: '2-digit', month: 'short'}) : '—';
        const printedCount = new Set(pagesState.flatMap(item => item.printed_ids || [])).size;
        document.getElementById('cfPatientStats').textContent = `Last visit ${lastLabel} · ${visits.length} visits · ${printedCount} printed · ${Math.max(0, visits.length - printedCount)} not printed`;
        saveBar.hidden = !page?.dirty;
        const printedActions = document.getElementById('cfPrintedActions');
        const unlockButton = document.getElementById('cfUnlockPage');
        if (printedActions) printedActions.hidden = !(page?.printed_ids || []).length;
        if (unlockButton) unlockButton.onclick = async () => {
            if (!window.confirm('This page must be reprinted fully. Unlock printed entries?')) return;
            const response = await fetch(app.dataset.saveUrl.replace(/save\/$/, `page/${activePageNumber}/unlock/`), {
                method: 'POST', headers: {'X-CSRFToken': csrfToken, 'X-Requested-With': 'XMLHttpRequest'}
            });
            if (!response.ok) return showToast('error', 'Could not unlock page.');
            pagesState = (await response.json()).pages;
            savedIds = snapshot();
            await switchToPage(activePageNumber);
        };
        pageLabel.textContent = count ? `Case File ${pageLabel.dataset.case} · ${pageLabelText(page)}` : '';
    }

    printPage.addEventListener('click', () => {
        const page = getPageObj(activePageNumber);
        const partial = (page.printed_ids || []).length && page.visit_ids.some(id => !(page.printed_ids || []).includes(id));
        window.open(page.print_url + (partial ? '?mode=new' : ''), '_blank', 'noopener');
    });
    printAll.addEventListener('click', () => window.open(printAll.dataset.url, '_blank', 'noopener'));
    if ('BroadcastChannel' in window) {
        const channel = new BroadcastChannel('case-file-' + app.dataset.patient);
        channel.onmessage = ({data}) => {
            if (data.pages) {
                const updated = new Map(data.pages.map(page => [page.page_number, page]));
                pagesState = pagesState.map(page => ({...page, ...(updated.get(page.page_number) || {})}));
                for (const page of data.pages) {
                    if (!pagesState.some(current => current.page_number === page.page_number)) pagesState.push(page);
                }
                savedIds = snapshot();
                renderVisitCards();
            }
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

    // The live sheet contains only the active page. Reuse the same dimensions and
    // typography for temporary fit checks, without redrawing the user's preview.
    const boxes = new Map(Array.from(bodyEl.querySelectorAll('.cf-box'), box => [Number(box.dataset.visitId), box]));
    const pending = new Map();
    const probe = document.createElement('div');
    probe.className = 'cf-a4-body cf-probe';
    probe.setAttribute('aria-hidden', 'true');
    probe.style.setProperty('--back-top', `${backTopMm}mm`);
    probe.style.setProperty('--back-bottom', `${backBottomMm}mm`);
    probe.style.setProperty('--back-side', `${backSideMm}mm`);
    sheetEl.append(probe);

    async function fetchBoxes(ids) {
        const response = await fetch(app.dataset.boxesUrl + '?ids=' + ids.join(','), {redirect: 'error'});
        if (!response.ok) throw new Error('Cannot load visits. Reload the builder.');
        const template = document.createElement('template');
        template.innerHTML = await response.text();
        for (const box of template.content.querySelectorAll('.cf-box')) {
            boxes.set(Number(box.dataset.visitId), box);
        }
        if (!ids.every(id => boxes.has(id))) throw new Error('Visit details unavailable.');
    }

    async function ensureBoxes(ids) {
        const missing = [...new Set(ids)].filter(id => !boxes.has(id) && !pending.has(id));
        for (let start = 0; start < missing.length; start += 30) {
            const batch = missing.slice(start, start + 30);
            const job = fetchBoxes(batch).finally(() => batch.forEach(id => pending.delete(id)));
            batch.forEach(id => pending.set(id, job));
        }
        await Promise.all(ids.map(id => pending.get(id)));
    }

    function usedFraction(body = bodyEl) {
        const items = body.querySelectorAll('.cf-box');
        if (!items.length) return 0;
        // Use unscaled layout pixels (offsetHeight/offsetTop), never screen-zoomed rects.
        const bodyHeight = body.offsetHeight || 1;
        const last = items[items.length - 1];
        const first = items[0];
        const height = (last.offsetTop + last.offsetHeight) - first.offsetTop;
        return height / bodyHeight;
    }

    function measure(ids, targetPage = getPageObj(activePageNumber)) {
        probe.classList.toggle('cf-probe-back', isBackPage(targetPage));
        probe.replaceChildren(...ids.map(id => boxes.get(id).cloneNode(true)));
        const fraction = usedFraction(probe);
        probe.replaceChildren();
        return fraction;
    }

    function fitDestination(visitId) {
        const ordered = [...pagesState].sort((a, b) => Number(a.page_number) - Number(b.page_number));
        for (const page of ordered) {
            if (page.page_number === activePageNumber || page.visit_ids.includes(visitId)) continue;
            if (measure([...page.visit_ids, visitId], page) <= 1) return page;
        }
        const next = nextPageMeta();
        return measure([visitId], next) <= 1 ? next : null;
    }

    const fitObserver = new IntersectionObserver(async entries => {
        const cards = entries.filter(entry => entry.isIntersecting).map(entry => entry.target);
        if (!cards.length) return;
        const current = getPageObj(activePageNumber).visit_ids;
        try {
            await ensureBoxes(cards.map(card => Number(card.dataset.visitId)));
            for (const card of cards) {
                if (!card.isConnected) continue;
                const visitId = Number(card.dataset.visitId);
                const ids = current.includes(visitId) ? current : [...current, visitId];
                const fitsHere = measure(ids) <= 1;
                const destination = card.querySelector('.cf-fit-destination');
                const noFit = card.querySelector('.cf-wont-fit-hint');
                const targetPage = fitsHere ? null : fitDestination(visitId);
                destination.hidden = !targetPage;
                if (targetPage) {
                    destination.textContent = `→ ${pageLabelText(targetPage)}`;
                    destination.dataset.pageNumber = String(targetPage.page_number);
                }
                noFit.hidden = fitsHere || !destination.hidden;
                fitObserver.unobserve(card);
            }
        } catch {
            // The add action retries a failed prefetch before changing the page.
        }
    });

    function renderPreview(visitIds) {
        const page = getPageObj(activePageNumber);
        const pinned = (page?.printed_ids || []).filter(id => visitIds.includes(id));
        const unprinted = visitIds.filter(id => !pinned.includes(id));
        const sortedIds = [...pinned, ...unprinted];
        bodyEl.replaceChildren(...sortedIds.map(id => boxes.get(id).cloneNode(true)));
        if (!sortedIds.length) {
            const empty = document.createElement('div');
            empty.className = 'cf-a4-empty';
            empty.textContent = 'Select visits to preview them on this A4 page.';
            bodyEl.append(empty);
        }
    }

    function updateMeter() {
        const page = getPageObj(activePageNumber);
        const serverLayout = (!page?.dirty && page?.layout?.has_all_heights) ? page.layout : null;
        const fraction = serverLayout ? serverLayout.used_fraction : usedFraction();
        const overflow = serverLayout ? !serverLayout.fits : fraction > 1;
        const almostFull = document.getElementById('cfAlmostFull');
        if (almostFull) almostFull.hidden = overflow || fraction < 0.95;
        const pct = serverLayout ? serverLayout.used_pct : Math.min(100, Math.round(fraction * 100));
        savePageBtn.disabled = saving || overflow;
        document.getElementById('cfOverflowWarning').hidden = !overflow;
        if (overflow) {
            let labels = [];
            if (serverLayout) {
                const limit = serverLayout.body_bottom_mm + serverLayout.tolerance_mm;
                labels = serverLayout.entries
                    .filter(entry => entry.bottom_mm > limit)
                    .map(entry => `Visit ${visitsById[entry.id]?.visit_no ?? entry.id}`);
            } else if (bodyEl.firstElementChild) {
                const limit = bodyEl.firstElementChild.offsetTop + bodyEl.offsetHeight;
                labels = Array.from(bodyEl.querySelectorAll('.cf-box'))
                    .filter(box => (box.offsetTop + box.offsetHeight) > limit)
                    .map(box => `Visit ${visitsById[box.dataset.visitId].visit_no}`);
            }
            document.getElementById('cfOverflowVisits').textContent = 'Visits outside the page: ' + labels.join(', ');
        }
        bodyEl.classList.toggle('is-overflowing', overflow);
        bodyEl.scrollTop = 0;
        if (meterLabel) {
            meterLabel.classList.toggle('cf-overflow-text', overflow);
            const hasPrinted = (page?.printed_ids || []).length > 0;
            const hasNew = (page?.visit_ids || []).some(id => !(page?.printed_ids || []).includes(id));
            const boxCount = bodyEl.querySelectorAll('.cf-box').length;
            const room = fraction > 0 ? Math.floor((1 - fraction) * boxCount / fraction) : 0;
            const estimate = room > 0 ? ` · room for ~${room} more visit${room === 1 ? '' : 's'}` : '';
            const fitNote = (hasPrinted && hasNew)
                ? (overflow ? ` · new sheet needed` : ` · fits on ${pageLabelText(page)}`)
                : '';
            meterLabel.textContent = overflow
                ? `${Math.ceil(fraction * 100)}% of page used · over capacity${fitNote}`
                : `${pct}% of page used${estimate}${fitNote}`;
        }
        if (activePageInfo) activePageInfo.textContent = `On: ${pageLabelText(page) || `Page ${activePageNumber}`}`;
        if (meterBar) {
            meterBar.style.width = `${pct}%`;
            meterBar.classList.toggle('is-high', fraction > 0.85);
            meterBar.classList.toggle('is-over', overflow);
        }
        if (meterProgress) meterProgress.setAttribute('aria-valuenow', String(pct));

        page.overflow = overflow;
    }

    function renderNavigator(pages) {
        const index = pages.findIndex(page => page.page_number === activePageNumber);
        const nav = document.createElement('div');
        nav.className = 'cf-navigator';
        function arrow(text, target, label) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'cf-page-tab';
            button.textContent = text;
            button.setAttribute('aria-label', label);
            button.disabled = !target;
            if (target) button.dataset.pageNumber = target.page_number;
            return button;
        }
        const activeObj = getPageObj(activePageNumber);
        const picker = document.createElement('label');
        picker.className = 'cf-picker';
        picker.textContent = `${pageLabelText(activeObj)} (${index + 1}/${pages.length}) ▾`;
        const select = document.createElement('select');
        select.setAttribute('aria-label', 'Choose case file page');
        for (const page of pages) {
            const tabStatus = page.dirty ? '● unsaved changes' : !page.visit_ids.length ? '○ empty' : (page.printed_ids || []).length === page.visit_ids.length ? '✓ printed' : '● unprinted';
            const status = page.overflow ? 'Overflow' : page.dirty ? 'Unsaved' : page.badge;
            const count = page.visit_ids.length;
            const option = new Option(`${tabStatus} · ${pageLabelText(page)} · ${count} visit${count === 1 ? '' : 's'}${status ? ' · ' + status : ''}`, page.page_number);
            option.selected = page.page_number === activePageNumber;
            select.add(option);
        }
        select.value = activePageNumber;
        select.addEventListener('change', () => switchToPage(Number(select.value)));
        picker.append(select);
        nav.append(arrow('‹', pages[index - 1], 'Previous page'), picker, arrow('›', pages[index + 1], 'Next page'));
        pageTabsEl.insertBefore(nav, newPageBtn);
    }

    function renderPageTabs() {
        updatePrintControls();
        if (!pageTabsEl || !newPageBtn) return;
        pageTabsEl.replaceChildren(newPageBtn);

        const sortedPages = [...pagesState].sort((a, b) => Number(a.page_number) - Number(b.page_number));
        if (sortedPages.length > 6) return renderNavigator(sortedPages);
        sortedPages.forEach(p => {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = `cf-page-tab${Number(p.page_number) === activePageNumber ? ' active' : ''}`;
            btn.dataset.pageNumber = String(p.page_number);
            btn.setAttribute('aria-pressed', Number(p.page_number) === activePageNumber);
            if (p.dirty) btn.classList.add('cf-draft');
            const label = document.createElement('span');
            label.textContent = pageLabelText(p);
            const state = document.createElement('span');
            const isPrinted = p.visit_ids.length && (p.printed_ids || []).length === p.visit_ids.length;
            state.className = `cf-tab-state ${p.dirty ? 'is-dirty' : isPrinted ? 'is-printed' : p.visit_ids.length ? 'is-unprinted' : 'is-empty'}`;
            state.textContent = p.dirty ? '● unsaved changes' : isPrinted ? '✓ printed' : p.visit_ids.length ? '● unprinted' : '○ empty';
            btn.append(label, state);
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

    function updateSheetSidePreview(page) {
        const back = isBackPage(page);
        if (sideCaptionEl) sideCaptionEl.textContent = back ? 'Back side · no letterhead' : 'Front side';
        sheetEl.classList.toggle('cf-back-sheet', back);
        sheetEl.style.setProperty('--back-top', `${backTopMm}mm`);
        sheetEl.style.setProperty('--back-bottom', `${backBottomMm}mm`);
        sheetEl.style.setProperty('--back-side', `${backSideMm}mm`);
        let backFooter = sheetEl.querySelector('.cf-back-footer');
        if (back && backFooterEnabled) {
            if (!backFooter) {
                backFooter = document.createElement('div');
                backFooter.className = 'cf-back-footer';
                sheetEl.append(backFooter);
            }
            const caseNo = pageLabel?.dataset?.case || '—';
            backFooter.textContent = `Case ${caseNo} · ${patientName} · Page ${page.page_number}`;
            backFooter.hidden = false;
        } else if (backFooter) {
            backFooter.hidden = true;
        }
    }

    async function switchToPage(pageNumber) {
        const page = getPageObj(pageNumber);
        if (!page || saving) return;
        if (page.visit_ids.some(id => !boxes.has(id))) {
            app.inert = true;
            try {
                await ensureBoxes(page.visit_ids);
            } catch (error) {
                showToast('error', error.message);
                renderPageTabs();
                return;
            } finally {
                app.inert = false;
            }
        }
        activePageNumber = page.page_number;
        app.dataset.activePage = String(activePageNumber);
        updateSheetSidePreview(page);
        renderPreview(page.visit_ids);
        updateMeter();
        renderPageTabs();
        renderVisitCards();
    }

    if (pageTabsEl) {
        pageTabsEl.addEventListener('click', event => {
            const tab = event.target.closest('.cf-page-tab');
            if (!tab) return;
            if (tab.id === 'cfNewPageBtn') {
                const meta = nextPageMeta();
                pagesState.push({ ...meta, visit_ids: [] });
                switchToPage(meta.page_number);
                return;
            }
            const pageNum = Number(tab.dataset.pageNumber);
            if (pageNum && pageNum !== activePageNumber) {
                switchToPage(pageNum);
            }
        });
    }

    if (visitListEl) {
        visitListEl.addEventListener('click', event => {
            const chip = event.target.closest('.cf-fit-destination');
            if (!chip || chip.hidden) return;
            const visitId = Number(chip.closest('.cf-visit-card').dataset.visitId);
            const owner = ownership().get(visitId) ?? null;
            moveVisit(visitId, chip.dataset.pageNumber, owner);
        });
        visitListEl.addEventListener('change', async event => {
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
            if ((pageObj.printed_ids || []).includes(vid)) { checkbox.checked = true; return; }
            if (!pageObj) {
                pageObj = { page_number: activePageNumber, visit_ids: [] };
                pagesState.push(pageObj);
            }

            if (checkbox.checked) {
                if (!boxes.has(vid)) {
                    app.inert = true;
                    try {
                        await ensureBoxes([vid]);
                    } catch (error) {
                        checkbox.checked = false;
                        showToast('error', error.message);
                        return;
                    } finally {
                        app.inert = false;
                    }
                }
                const nextIds = [...pageObj.visit_ids.map(Number), vid];
                const pinned = (pageObj.printed_ids || []).filter(id => nextIds.includes(id));
                const orderedNext = [...pinned, ...sortVisitIdsOldestFirst(nextIds.filter(id => !pinned.includes(id)))];
                renderPreview(orderedNext);
                if (usedFraction() > 1) {
                    checkbox.checked = false;
                    renderPreview(pageObj.visit_ids);
                    showToast('error', `Not enough space on Page ${activePageNumber} \u2013 use a new page`);
                    return;
                }
                pageObj.visit_ids = orderedNext;
            } else {
                pageObj.visit_ids = pageObj.visit_ids.map(Number).filter(id => id !== vid);
                renderPreview(pageObj.visit_ids);
            }

            const original = savedIds.get(activePageNumber) || [];
            pageObj.dirty = original.length !== pageObj.visit_ids.length || original.some(id => !pageObj.visit_ids.includes(id));
            pageObj.overflow = usedFraction() > 1;
            renderPageTabs();
            renderVisitCards();
            updateMeter();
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
            if (movedId && number === target) {
                const pinned = (draft.printed_ids || []).filter(id => ids.includes(id));
                const combined = [...ids, movedId];
                ids = [...pinned, ...sortVisitIdsOldestFirst(combined.filter(id => !pinned.includes(id)))];
            }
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
        // The destination was checked before sending. Unchanged pages need no new layout.
        const overflow = new Map(before.map(page => [page.page_number, page.overflow]));
        for (const page of pagesState) {
            page.overflow = page.page_number === target ? false : overflow.get(page.page_number);
        }
    }

    async function saveRequest(payload) {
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
        if (!response.ok || !data.success) throw new Error(data.error || 'Could not save page.');
        return data;
    }

    async function persist(payload) {
        if (saving) return;
        saving = true;
        app.inert = true;
        savePageBtn.disabled = true;
        try {
            const data = await saveRequest(payload);
            mergeSavedPages(data, payload.move_visit_id);
            const message = payload.move_visit_id ? `Visit moved to Page ${data.active_page_number}.`
                : data.deleted ? 'Empty page removed.' : `Page ${activePageNumber} saved.`;
            showToast('success', message);
        } catch (error) {
            showToast('error', error.message);
        } finally {
            saving = false;
            await switchToPage(activePageNumber);
            app.inert = false;
        }
    }

    async function moveVisit(vid, destination, sourceNumber = activePageNumber) {
        const targetMeta = destination === 'new' ? nextPageMeta() : (getPageObj(Number(destination)) || nextPageMeta());
        const number = targetMeta ? targetMeta.page_number : Number(destination);
        const ids = [...(savedIds.get(number) || []), vid];
        const target = getPageObj(number);
        app.inert = true;
        try {
            await ensureBoxes([...ids, ...(target?.visit_ids || [])]);
        } catch (error) {
            showToast('error', error.message);
            return;
        } finally {
            app.inert = false;
        }
        const fraction = measure(ids, targetMeta);
        const fits = fraction <= 1 && (!target?.dirty || measure([...target.visit_ids, vid], targetMeta) <= 1);
        if (!fits) {
            showToast('error', `Not enough space on ${pageLabelText(targetMeta) || 'Page ' + number}`);
            return;
        }
        const payload = {page_number: number, visit_ids: ids, used_fraction: fraction};
        if (sourceNumber != null) Object.assign(payload, {move_from: sourceNumber, move_visit_id: vid});
        persist(payload);
    }

    savePageBtn.addEventListener('click', () => {
        const page = getPageObj(activePageNumber);
        const fraction = usedFraction();
        if (fraction > 1) {
            switchToPage(activePageNumber);
            return;
        }
        persist({page_number: activePageNumber, visit_ids: page.visit_ids, used_fraction: fraction});
    });

    const confirmDialog = document.getElementById('cfArrangeDialog');
    function unplaced() {
        const owners = ownership();
        return visits.filter(visit => !owners.has(visit.id)).reverse().map(visit => visit.id);
    }

    arrange.addEventListener('click', () => {
        const count = unplaced().length;
        if (!count || saving) return;
        document.getElementById('cfArrangeText').textContent =
            `Place ${count} unassigned visit${count === 1 ? '' : 's'} oldest first, starting on the last page? Each affected page will be saved. Existing pages stay in order.`;
        confirmDialog.returnValue = '';
        confirmDialog.showModal();
    });
    confirmDialog.addEventListener('close', () => {
        if (confirmDialog.returnValue === 'arrange') autoArrange();
    });

    function report(message) {
        const result = document.getElementById('cfArrangeResult');
        result.textContent = message;
        bootstrap.Toast.getOrCreateInstance(result, {delay: 6000}).show();
    }

    async function autoArrange() {
        const free = unplaced();
        if (saving || !free.length) return;
        saving = app.inert = true;
        updatePrintControls();
        const placed = [];
        const oversized = [];
        let error = '';
        try {
            await document.fonts.ready;
            await ensureBoxes([...pagesState.flatMap(page => page.visit_ids), ...free]);
            const orderedPages = [...pagesState].sort((a, b) => Number(a.page_number) - Number(b.page_number));
            const firstAvailable = orderedPages.find(page => measure([...(savedIds.get(page.page_number) || []), free[0]], page) <= 1);
            const lastPage = orderedPages.at(-1);
            let currentMeta = firstAvailable || (lastPage ? nextPageMeta(lastPage) : nextPageMeta());
            let number = currentMeta.page_number;
            let draft = getPageObj(number);
            const original = savedIds.get(number) || [];
            arrange.textContent = 'Measuring…';
            const plan = [];
            let ids = [...original];
            let additions = [];
            function finishPage() {
                if (!additions.length) return;
                plan.push({number, ids, additions, fraction: measure(ids, currentMeta)});
            }
            for (const id of free) {
                // A manual edit must still fit after saving the automatic additions.
                if (measure([...ids, id], currentMeta) > 1 ||
                    (draft?.dirty && measure([...draft.visit_ids, ...additions, id], currentMeta) > 1)) {
                    if (measure([id], currentMeta) > 1 && measure([id], nextPageMeta(currentMeta)) > 1) {
                        oversized.push(visitsById[id].visit_no);
                        continue;
                    }
                    finishPage();
                    const following = nextPageMeta(currentMeta);
                    currentMeta = getPageObj(following.page_number) || following;
                    number = currentMeta.page_number;
                    ids = [...(savedIds.get(number) || [])];
                    additions = [];
                    draft = getPageObj(number);
                }
                ids.push(id);
                additions.push(id);
            }
            finishPage();

            for (const entry of plan) {
                arrange.textContent = 'Saving page ' + entry.number + '…';
                const data = await saveRequest({
                    page_number: entry.number, visit_ids: entry.ids, used_fraction: entry.fraction,
                    expected_ids: savedIds.get(entry.number) || [],
                });
                const saved = data.pages.find(page => page.page_number === entry.number);
                const page = getPageObj(entry.number);
                savedIds.set(entry.number, [...saved.visit_ids]);
                if (page?.dirty) {
                    // Keep unrelated manual edits in the draft, outside this transaction.
                    const merged = [...page.visit_ids, ...entry.additions];
                    const pinned = (saved.printed_ids || []).filter(id => merged.includes(id));
                    const combined = [...pinned, ...sortVisitIdsOldestFirst(merged.filter(id => !pinned.includes(id)))];
                    Object.assign(page, saved, {visit_ids: combined, dirty: true});
                } else if (page) {
                    Object.assign(page, saved);
                } else {
                    pagesState.push(saved);
                }
                placed.push(entry);
            }
        } catch (err) {
            error = err.message || 'Could not finish arranging. Reload to check saved pages.';
        } finally {
            saving = app.inert = false;
            arrange.replaceChildren(arrangeIcon, ' Auto-arrange');
            updatePrintControls();
        }
        const count = placed.reduce((n, page) => n + page.additions.length, 0);
        if (count) {
            filter = 'current';
            search.value = '';
            limit = 30;
            await switchToPage(placed[0].number);
        } else {
            renderVisitCards();
        }
        const range = placed.length > 1 ? 'pages ' + placed[0].number + '–' + placed.at(-1).number
            : placed.length ? 'page ' + placed[0].number : '';
        const summary = count ? `Placed ${count} visit${count === 1 ? '' : 's'} on ${range}` : 'No visits placed';
        const skipped = oversized.length ? 'Too tall for one page: Visit ' + oversized.join(', ') : '';
        report([summary, skipped, error].filter(Boolean).join('. '));
    }

    async function init() {
        app.inert = true;
        scalePreview();
        try {
            const response = await fetch(app.dataset.visitsUrl, {headers: {Accept: 'application/json'}});
            if (!response.ok) throw new Error();
            ({visits} = await response.json());
            for (const visit of visits) {
                visit.year = visit.date_iso.slice(0, 4);
                visit.month = visit.date_display.slice(3) || 'Undated';
                const numericDate = visit.date_iso.split('-').reverse().join('/');
                visit.search = [visit.date_iso, numericDate, visit.date_display, visit.diagnosis, ...visit.medicines]
                    .join(' ').toLowerCase();
                visitsById[visit.id] = visit;
            }
            filter = unplaced().length ? 'free' : 'current';
            await document.fonts.ready;
            await switchToPage(activePageNumber);
        } catch {
            document.getElementById('cfPatientStats').textContent = 'Patient visit statistics unavailable';
            document.getElementById('cfNoVisits').textContent = 'Could not load visits. Reload the builder to try again.';
            return;
        }
        app.inert = false;
    }

    window.addEventListener('resize', scalePreview);
    init();
})();
