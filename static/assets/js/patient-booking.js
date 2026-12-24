(() => {
  const byId = id => document.getElementById(id);
  const form = byId('appointmentForm');
  const fields = form.elements;
  const days = byId('bkDays');
  const times = byId('bkSlots');
  const labels = JSON.parse(byId('bkSlotLabels').textContent);
  const submit = byId('submitBtn');
  const submitLabel = submit.innerHTML;
  let booking = false;
  let pending;

  function syncPatient() {
    const choice = form.querySelector('[name=for_whom]:checked');
    fields.namedItem('name').value = choice.dataset.name;
    fields.phone.value = choice.dataset.phone;
    fields.family_member_id.value = choice.value === 'self' ? '' : choice.value.slice(7);
    byId('bkPatient').textContent = choice.dataset.name;
  }

  function move(direction) {
    days.scrollBy({ left: direction * days.clientWidth * 0.85, behavior: 'smooth' });
  }
  function updateArrows() {
    byId('bkPrev').disabled = days.scrollLeft <= 1;
    byId('bkNext').disabled = days.scrollLeft + days.clientWidth >= days.scrollWidth - 1;
  }
  byId('bkPrev').onclick = () => move(-1);
  byId('bkNext').onclick = () => move(1);
  days.addEventListener('scroll', updateArrows);
  window.addEventListener('resize', updateArrows);
  updateArrows();
  for (const event of ['focusin', 'pointerover', 'click']) {
    days.addEventListener(event, e => {
      byId('bkHint').textContent = e.target.closest('label')?.dataset.tip || '';
    });
  }
  days.addEventListener('pointerleave', () => { byId('bkHint').textContent = ''; });

  function renderSlots(available) {
    times.replaceChildren();
    if (!available.length) {
      times.textContent = 'No slots left';
      return;
    }
    const groups = new Map();
    for (const label of labels) {
      const hour = parseInt(label, 10) % 12 + (label.endsWith('PM') ? 12 : 0);
      const period = hour < 12 ? 'Morning' : hour < 17 ? 'Afternoon' : 'Evening';
      if (!groups.has(period)) {
        const heading = document.createElement('h3');
        heading.textContent = period;
        const list = document.createElement('div');
        list.className = 'bk-options';
        times.append(heading, list);
        groups.set(period, list);
      }
      const chip = document.createElement('label');
      const radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = 'time_slot';
      radio.required = true;
      radio.value = label;
      radio.disabled = !available.includes(label);
      const text = document.createElement('span');
      text.textContent = label.replace(/^0/, '');
      chip.append(radio, text);
      groups.get(period).append(chip);
    }
  }

  async function loadTimes(choice) {
    pending?.abort();
    pending = new AbortController();
    const { signal } = pending;
    byId('bkDate').textContent = choice.dataset.label;
    byId('bkTime').textContent = '—';
    submit.disabled = true;
    times.textContent = 'Loading times…';
    times.classList.add('bk-loading');
    const url = new URL(form.dataset.slots, location.origin);
    url.searchParams.set('appointment_date', choice.value);
    try {
      const response = await fetch(url, { signal, cache: 'no-store' });
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (!signal.aborted) renderSlots(data.slots);
    } catch {
      if (signal.aborted) return;
      times.textContent = 'Could not load times. ';
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.textContent = 'Try again';
      retry.onclick = () => loadTimes(choice);
      times.append(retry);
    } finally {
      if (!signal.aborted) times.classList.remove('bk-loading');
    }
  }

  form.addEventListener('change', ({ target }) => {
    if (target.name === 'for_whom') syncPatient();
    if (target.name === 'date') loadTimes(target);
    if (target.name === 'time_slot') {
      byId('bkTime').textContent = target.value.replace(/^0/, '');
      submit.disabled = booking || !fields.date.value;
    }
  });
  form.addEventListener('submit', e => {
    if (booking || submit.disabled || !fields.date.value || !fields.time_slot?.value) {
      e.preventDefault();
      return;
    }
    booking = true;
    submit.disabled = true;
    submit.setAttribute('aria-busy', 'true');
    submit.innerHTML = '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span> Booking…';
  });
  window.addEventListener('pageshow', () => {
    booking = false;
    submit.disabled = true;
    submit.removeAttribute('aria-busy');
    submit.innerHTML = submitLabel;
    syncPatient();
    const selected = days.querySelector(':checked');
    if (selected) loadTimes(selected);
  });

  const modal = byId('addMemberModal');
  const error = byId('memberError');
  const add = byId('bkAdd');
  const save = byId('saveMember');
  function close() {
    modal.classList.remove('active');
    add.focus();
  }
  add.onclick = () => {
    modal.querySelectorAll('input,select').forEach(input => { input.value = ''; });
    error.textContent = '';
    modal.classList.add('active');
    byId('memberName').focus();
  };
  byId('closeAddMember').onclick = byId('closeAddMemberHeader').onclick = close;
  modal.onclick = e => { if (e.target === modal) close(); };
  modal.onkeydown = e => { if (e.key === 'Escape') close(); };
  save.onclick = async () => {
    const values = {
      name: byId('memberName').value.trim(), relation: byId('memberRelation').value,
      phone: byId('memberPhone').value.trim(), gender: byId('memberGender').value,
      dob: byId('memberDob').value, bld_grop: byId('memberBloodGroup').value
    };
    if (!values.name || !values.relation) {
      error.textContent = 'Name and relation are required.';
      return;
    }
    if (!byId('memberDob').reportValidity()) return;
    save.disabled = true;
    try {
      const response = await fetch(modal.dataset.url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': fields.csrfmiddlewaretoken.value },
        body: JSON.stringify(values)
      });
      const data = await response.json();
      if (!data.success) {
        error.textContent = data.error;
        return;
      }
      const member = data.member;
      const chip = byId('bkPeople').querySelector('label').cloneNode(true);
      const radio = chip.querySelector('input');
      radio.value = 'member_' + member.id;
      radio.dataset.name = member.name;
      radio.dataset.phone = member.phone || '';
      chip.querySelector('span').textContent = member.name + ' · ' + member.relation;
      add.before(chip);
      radio.checked = true;
      syncPatient();
      close();
    } catch {
      error.textContent = 'Could not save the family member. Please try again.';
    } finally {
      save.disabled = false;
    }
  };
})();
