(() => {
  const root = document.querySelector('.pp-wrap');
  const personal = root.querySelector('#personal');
  const params = new URLSearchParams(location.search);
  const family = root.querySelector('#family form');
  let memberUrl;

  function editDetails(field) {
    personal.showModal();
    personal.querySelector('form').elements.namedItem(field)?.focus();
  }

  root.querySelectorAll('[data-open]').forEach(button => {
    button.addEventListener('click', () => {
      if (button.dataset.open === 'personal') return editDetails(button.dataset.focus);
      family.reset();
      memberUrl = button.dataset.url || family.action;
      family.querySelector('h2').textContent = button.dataset.url ? 'Edit family member' : 'Add family member';
      family.querySelector('[role=alert]').hidden = true;
      for (const input of family.elements) {
        if (input.name && Object.hasOwn(button.dataset, input.name)) input.value = button.dataset[input.name];
      }
      family.closest('dialog').showModal();
    });
  });
  root.querySelectorAll('[data-close]').forEach(button => {
    button.addEventListener('click', () => button.closest('dialog').close());
  });
  personal.addEventListener('close', () => {
    personal.querySelector('form').reset();
    if (params.has('edit')) history.replaceState(null, '', '?tab=overview');
  });
  if (params.get('edit') === '1') editDetails(params.get('field'));

  async function submit(url, body) {
    const response = await fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': personal.querySelector('[name=csrfmiddlewaretoken]').value
      },
      body: JSON.stringify(body)
    });
    const result = await response.json();
    if (!result.success) throw new Error(result.error || 'Please try again.');
    location.reload();
  }
  family?.addEventListener('submit', async event => {
    event.preventDefault();
    const error = family.querySelector('[role=alert]');
    event.submitter.disabled = true;
    try {
      await submit(memberUrl, Object.fromEntries(new FormData(family)));
    } catch (e) {
      error.textContent = e.message;
      error.hidden = false;
      event.submitter.disabled = false;
    }
  });
  root.querySelectorAll('[data-delete]').forEach(button => {
    button.addEventListener('click', async () => {
      if (!confirm('Delete ' + button.dataset.label + '?')) return;
      try {
        await submit(button.dataset.delete, {});
      } catch (e) {
        alert(e.message);
      }
    });
  });

  const file = root.querySelector('.pp-drop input');
  file?.addEventListener('change', () => {
    root.querySelector('.pp-drop strong').textContent = file.files[0]?.name || 'Drop a file here or browse';
  });
  const tabs = root.querySelector('.pp-tabs');
  const active = tabs.querySelector('[aria-current]');
  tabs.scrollLeft = active.offsetLeft - (tabs.clientWidth - active.offsetWidth) / 2;
})();
