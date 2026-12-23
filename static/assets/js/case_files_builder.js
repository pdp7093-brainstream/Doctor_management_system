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

    let activePageNumber = Number(app.dataset.activePage || 1);
    if (!pagesState.length) {
        pagesState = [{ page_number: 1, visit_ids: [] }];
        activePageNumber = 1;
    }

    const snapshot = () => new Map(pagesState.map(page => [page.page_number, [...page.visit_ids]]));
    const nextPageNumber = () => Math.max(...pagesState.map(page => page.page_number)) + 1;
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
        const other = owner != null && owner !== activePageNumber;
        card.dataset.visitId = id;
        card.dataset.visitNo = number;
        card.classList.toggle('is-selected', current);
        card.classList.toggle('is-other-page', other);
        const check = card.querySelector('input');
        check.value = id;
        check.checked = current;
        check.disabled = other;
        check.setAttribute('aria-label', 'Include Visit ' + number);
        card.querySelector('.cf-visit-title').textContent = visit.date_display.slice(0, 6) + ' · Visit ' + number;
        card.querySelector('.cf-visit-meta').textContent = ' · ' + medicines.length + (medicines.length === 1 ? ' med' : ' meds');
        card.querySelector('.cf-dx').textContent = ' · Dx: ' + (diagnosis || '—');
        card.querySelector('label').title = [visit.date_display, diagnosis, ...medicines].filter(Boolean).join(' · ');
        if (current || other) {
            const badge = card.querySelector('.cf-visit-page-badge');
            badge.hidden = false;
            badge.textContent = 'Page ' + owner;
        }
        card.querySelector('summary').setAttribute('aria-label', 'Actions for Visit ' + number);
        const links = card.querySelectorAll('a');
        links[0].href = visit.view_url;
        links[1].href = visit.print_url;
        const move = card.querySelector('.cf-move');
        move.setAttribute('aria-label', 'Move Visit ' + number + ' to another page');
        if (current) {
            move.hidden = false;
            const choices = pagesState.map(p => p.page_number).filter(n => n !== activePageNumber).sort((a,b) => a-b);
            move.replaceChildren(new Option('Move to…', ''),
                ...choices.map(n => new Option('Page ' + n, n)), new Option('New page', 'new'));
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

    // The live sheet contains only the active page. Reuse the same dimensions and
    // typography for temporary fit checks, without redrawing the user's preview.
    const boxes = new Map(Array.from(bodyEl.querySelectorAll('.cf-box'), box => [Number(box.dataset.visitId), box]));
    const pending = new Map();
    const probe = document.createElement('div');
    probe.className = 'cf-a4-body cf-probe';
    probe.setAttribute('aria-hidden', 'true');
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
        const first = body.querySelector('.cf-box');
        if (!first) return 0;
        const height = body.lastElementChild.getBoundingClientRect().bottom - first.getBoundingClientRect().top;
        return height / body.getBoundingClientRect().height;
    }

    function measure(ids) {
        probe.replaceChildren(...ids.map(id => boxes.get(id).cloneNode(true)));
        const fraction = usedFraction(probe);
        probe.replaceChildren();
        return fraction;
    }

    const fitObserver = new IntersectionObserver(async entries => {
        const cards = entries.filter(entry => entry.isIntersecting).map(entry => entry.target);
        if (!cards.length) return;
        const current = getPageObj(activePageNumber).visit_ids;
        try {
            await ensureBoxes(cards.map(card => Number(card.dataset.visitId)));
            for (const card of cards) {
                if (!card.isConnected) continue;
                const ids = [...current, Number(card.dataset.visitId)];
                card.querySelector('.cf-wont-fit-hint').hidden = measure(ids) <= 1;
                fitObserver.unobserve(card);
            }
        } catch {
            // The add action retries a failed prefetch before changing the page.
        }
    });

    function renderPreview(visitIds) {
        const sortedIds = sortVisitIdsOldestFirst(visitIds);
        bodyEl.replaceChildren(...sortedIds.map(id => boxes.get(id).cloneNode(true)));
        if (!sortedIds.length) {
            const empty = document.createElement('div');
            empty.className = 'cf-a4-empty';
            empty.textContent = 'Select visits to preview them on this A4 page.';
            bodyEl.append(empty);
        }
    }

    function updateMeter() {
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

        getPageObj(activePageNumber).overflow = overflow;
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
        const picker = document.createElement('label');
        picker.className = 'cf-picker';
        picker.textContent = 'Page ' + activePageNumber + ' of ' + pages[pages.length - 1].page_number + ' ▾';
        const select = document.createElement('select');
        select.setAttribute('aria-label', 'Choose case file page');
        for (const page of pages) {
            const dot = page.overflow ? '🔴' : page.dirty || page.changed ? '🟠' : page.badge ? '🟢' : '⚪';
            const status = page.overflow ? 'Overflow' : page.dirty ? 'Unsaved' : page.badge;
            const count = page.visit_ids.length;
            const option = new Option(`${dot} Page ${page.page_number} · ${count} visit${count === 1 ? '' : 's'}${status ? ' · ' + status : ''}`, page.page_number);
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

    async function moveVisit(vid, destination) {
        const number = destination === 'new' ? nextPageNumber() : Number(destination);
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
        const fraction = measure(ids);
        const fits = fraction <= 1 && (!target?.dirty || measure([...target.visit_ids, vid]) <= 1);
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
            let number = nextPageNumber() - 1;
            let draft = getPageObj(number);
            const original = savedIds.get(number) || [];
            arrange.textContent = 'Measuring…';
            await ensureBoxes([...original, ...free]);
            const plan = [];
            let ids = [...original];
            let additions = [];
            function finishPage() {
                if (!additions.length) return;
                plan.push({number, ids, additions, fraction: measure(ids)});
            }
            for (const id of free) {
                // A manual edit must still fit after saving the automatic additions.
                if (measure([...ids, id]) > 1 ||
                    (draft?.dirty && measure([...draft.visit_ids, ...additions, id]) > 1)) {
                    if (measure([id]) > 1) {
                        oversized.push(visitsById[id].visit_no);
                        continue;
                    }
                    finishPage();
                    number++;
                    ids = [];
                    additions = [];
                    draft = null;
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
                    const combined = sortVisitIdsOldestFirst([...page.visit_ids, ...entry.additions]);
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
            document.getElementById('cfVisitCount').textContent = visits.length + (visits.length === 1 ? ' visit' : ' visits');
            filter = unplaced().length ? 'free' : 'current';
            await document.fonts.ready;
            await switchToPage(activePageNumber);
        } catch {
            document.getElementById('cfVisitCount').textContent = 'Visits unavailable';
            document.getElementById('cfNoVisits').textContent = 'Could not load visits. Reload the builder to try again.';
            return;
        }
        app.inert = false;
    }

    window.addEventListener('resize', scalePreview);
    init();
})();
