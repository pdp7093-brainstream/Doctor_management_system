document.addEventListener('DOMContentLoaded', function () {
  var mq = window.matchMedia('(max-width: 767.98px)');
  var activePanel = null;
  var backdrop = null;
  var previousBodyOverflow = '';
  var closingPanels = new WeakSet();

  function getPanelTrigger(panel) {
    if (panel.hasAttribute('data-filter-collapse')) {
      return panel.querySelector(':scope > .fp-header');
    }
    return panel.id ? document.querySelector('[aria-controls="' + panel.id + '"]') : null;
  }

  function panelIsOpen(panel) {
    if (panel.hasAttribute('data-filter-collapse')) return panel.classList.contains('filter-open');
    var trigger = getPanelTrigger(panel);
    return !panel.classList.contains('d-none') && (!trigger || trigger.getAttribute('aria-expanded') !== 'false');
  }

  function releaseSheet(panel) {
    if (panel && activePanel && activePanel !== panel) return;
    if (!activePanel && !backdrop) return;
    if (activePanel && (!panel || activePanel === panel)) activePanel = null;
    if (backdrop) {
      backdrop.remove();
      backdrop = null;
    }
    document.body.style.overflow = previousBodyOverflow;
  }

  function withoutObserver(panel, fn) {
    var observer = panel && panel._filterPanelObserver;
    if (observer) {
      observer.takeRecords();
      observer.disconnect();
    }
    try {
      fn();
    } finally {
      if (observer) {
        observer.takeRecords();
        observer.observe(panel, { attributes: true, attributeFilter: ['class'] });
      }
    }
  }

  function closePanel(panel) {
    if (!panel) return;
    withoutObserver(panel, function () {
      var trigger = getPanelTrigger(panel);
      if (panel.hasAttribute('data-filter-collapse')) {
        if (trigger) trigger.setAttribute('aria-expanded', 'false');
        if (mq.matches) panel.classList.remove('is-open');
        if (mq.matches && panel.classList.contains('open')) {
          beginPanelClose(panel);
        } else {
          panel.classList.remove('filter-open');
        }
      } else {
        if (trigger) trigger.setAttribute('aria-expanded', 'false');
        if (mq.matches && panel.classList.contains('open')) {
          beginPanelClose(panel);
        } else {
          panel.classList.add('d-none');
        }
      }
      panel.classList.remove('open', 'sheet-opening');
      releaseSheet(panel);
    });
  }

  function beginPanelClose(panel) {
    withoutObserver(panel, function () {
      if (!mq.matches || !panel.classList.contains('open')) {
        panel.classList.add('d-none');
        return;
      }
      closingPanels.add(panel);
      if (panel.hasAttribute('data-filter-collapse')) panel.classList.add('sheet-closing');
      panel.classList.remove('d-none', 'open');
      releaseSheet(panel);
      window.setTimeout(function () {
        withoutObserver(panel, function () {
          if (closingPanels.has(panel)) {
            if (panel.hasAttribute('data-filter-collapse')) panel.classList.remove('filter-open', 'sheet-closing');
            else if (!panelIsOpen(panel)) panel.classList.add('d-none');
          }
          closingPanels.delete(panel);
        });
      }, 320);
    });
  }

  function showSheet(panel) {
    if (!mq.matches || closingPanels.has(panel) || !panelIsOpen(panel)) return;
    withoutObserver(panel, function () {
      if (panel.classList.contains('sheet-closing')) {
        panel.classList.remove('sheet-closing');
      }
      var shouldAnimate = !panel.classList.contains('open') && !panel.classList.contains('sheet-opening');
      if (shouldAnimate) panel.classList.add('sheet-opening');
      if (activePanel && activePanel !== panel) closePanel(activePanel);
      if (activePanel !== panel) previousBodyOverflow = document.body.style.overflow;
      activePanel = panel;
      if (!backdrop) {
        backdrop = document.createElement('div');
        backdrop.className = 'filter-backdrop';
        backdrop.addEventListener('click', function (event) {
          event.stopPropagation();
          closePanel(activePanel);
        });
        document.body.appendChild(backdrop);
      }
      document.body.style.overflow = 'hidden';
      if (shouldAnimate) {
        window.requestAnimationFrame(function () {
          withoutObserver(panel, function () {
            if (activePanel === panel && panelIsOpen(panel)) panel.classList.add('open');
            panel.classList.remove('sheet-opening');
          });
        });
      }
    });
  }

  function syncPanel(panel) {
    withoutObserver(panel, function () {
      if (!mq.matches) {
        if (
          panel.classList.contains('open') ||
          panel.classList.contains('sheet-opening') ||
          panel.classList.contains('sheet-closing')
        ) {
          panel.classList.remove('open', 'sheet-opening', 'sheet-closing');
        }
        closingPanels.delete(panel);
        releaseSheet(panel);
        return;
      }
      if (panelIsOpen(panel)) {
        closingPanels.delete(panel);
        showSheet(panel);
      } else if (panel.classList.contains('open')) {
        beginPanelClose(panel);
      } else {
        releaseSheet(panel);
      }
    });
  }

  function preparePanel(panel) {
    panel.classList.add('filter-panel');
    var isCollapsibleCard = panel.hasAttribute('data-filter-collapse');
    var header = isCollapsibleCard
      ? panel.querySelector(':scope > .card-header, :scope > .dc-card-header')
      : panel.firstElementChild;
    var body = isCollapsibleCard
      ? panel.querySelector(':scope > .card-body, :scope > .dc-card-body')
      : null;
    if (header) header.classList.add('fp-header');

    if (isCollapsibleCard && body) {
      body.classList.add('fp-body');
      if (!header.querySelector('.filter-sheet-close')) {
        var closeMark = document.createElement('span');
        closeMark.className = 'filter-sheet-close';
        closeMark.setAttribute('role', 'button');
        closeMark.setAttribute('tabindex', '0');
        closeMark.setAttribute('aria-label', 'Close filters');
        closeMark.textContent = '×';
        header.appendChild(closeMark);
        closeMark.addEventListener('click', function (event) {
          event.stopPropagation();
          closePanel(panel);
        });
        closeMark.addEventListener('keydown', function (event) {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            event.stopPropagation();
            closePanel(panel);
          }
        });
      }
    } else {
      var children = Array.prototype.slice.call(panel.children);
      var footer = children.length > 1 ? children[children.length - 1] : null;
      if (footer && footer !== header) footer.classList.add('fp-footer');
      if (header && footer && header !== footer && !panel.querySelector(':scope > .fp-body')) {
        var bodyWrap = document.createElement('div');
        bodyWrap.className = 'fp-body';
        var node = header.nextElementSibling;
        while (node && node !== footer) {
          var next = node.nextElementSibling;
          bodyWrap.appendChild(node);
          node = next;
        }
        panel.insertBefore(bodyWrap, footer);
      }
    }

    panel.querySelectorAll('.btn-close').forEach(function (button) {
      button.addEventListener('click', function (event) {
        event.stopPropagation();
        closePanel(panel);
      });
    });
    panel.addEventListener('submit', function () { closePanel(panel); });
    panel.querySelectorAll('button[type="reset"], #filterResetBtn').forEach(function (button) {
      button.addEventListener('click', function () { closePanel(panel); });
    });

    var observer = new MutationObserver(function () { syncPanel(panel); });
    observer.observe(panel, { attributes: true, attributeFilter: ['class'] });
    panel._filterPanelObserver = observer;
  }

  document.querySelectorAll('.medicine-filter-panel, .therapy-filter-panel, [data-filter-collapse]').forEach(function (panel) {
    preparePanel(panel);
    if (!panel.hasAttribute('data-filter-collapse')) {
      panel.classList.add('filter-panel');
      if (panel.classList.contains('d-none')) panel.classList.remove('open');
    }
    syncPanel(panel);
  });

  document.addEventListener('keydown', function (event) {
    if ((event.key === 'Escape' || event.key === 'Esc') && activePanel) closePanel(activePanel);
  });

  if (mq.addEventListener) mq.addEventListener('change', function () {
    document.querySelectorAll('.filter-panel').forEach(syncPanel);
  });

  document.querySelectorAll('[data-filter-collapse]').forEach(function (card) {
    var head = card.querySelector(':scope > .card-header, :scope > .dc-card-header');
    var body = card.querySelector(':scope > .card-body, :scope > .dc-card-body');
    if (!head || !body) return;
    head.classList.add('filter-collapse-head');
    head.setAttribute('role', 'button');
    head.setAttribute('tabindex', '0');
    var icon = document.createElement('i');
    icon.className = 'bi bi-chevron-down filter-collapse-icon';
    head.appendChild(icon);
    var hasValue = Array.prototype.some.call(body.querySelectorAll('input, select'), function (el) {
      if (el.type === 'checkbox' || el.type === 'radio') return el.checked;
      if (['hidden', 'button', 'submit', 'reset'].indexOf(el.type) !== -1) return false;
      var v = (el.value || '').trim().toLowerCase();
      return v !== '' && v !== 'all';
    });
    function setOpen(open) {
      card.classList.toggle('filter-open', open);
      if (mq.matches) card.classList.toggle('is-open', open);
      head.setAttribute('aria-expanded', open ? 'true' : 'false');
    }
    setOpen(hasValue && !mq.matches);
    function toggle() {
      if (!mq.matches) return;
      if (card.classList.contains('filter-open')) closePanel(card);
      else setOpen(true);
    }
    head.addEventListener('click', toggle);
    head.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); }
    });
  });
});
document.addEventListener('hide.bs.modal', function () {
  if (document.activeElement && typeof document.activeElement.blur === 'function') {
    document.activeElement.blur();
  }
});
