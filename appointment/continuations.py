"""Case-scoped prescription history and display of continued doses."""
from collections import defaultdict

from django.db import transaction
from django.db.models import Q

from medicine import doses
from .mixes import save_mix
from .models import PrescriptionItem, parse_dosage


def editor_items():
    return PrescriptionItem.objects.select_related(
        'medicine_variant__medicine__medicine_type', 'mix'
    ).prefetch_related('mix__ingredients__medicine__medicine')


def prepare_editor(items):
    for item in items:
        (item.parsed_morning, item.parsed_afternoon, item.parsed_evening,
         item.parsed_night, item.parsed_meal) = parse_dosage(item.dosage)
        item.parsed_sevan_kaal_label = item.get_sevan_kaal_display()
        item.parsed_anupana = item.anupana
    return items


def earlier_items(visit):
    appt = visit.appointment
    return editor_items().select_related('prescription__visit__appointment').filter(
        prescription__visit__patient_id=visit.patient_id,
        prescription__visit__appointment__family_member_id=appt.family_member_id,
    ).filter(
        Q(prescription__visit__appointment__appointment_date__lt=appt.appointment_date)
        | (Q(prescription__visit__appointment__appointment_date=appt.appointment_date)
           & (Q(prescription__visit__appointment__time_slot__lt=appt.time_slot)
              | Q(prescription__visit__appointment__time_slot=appt.time_slot,
                  prescription__visit_id__lt=visit.pk)))
    ).order_by('-prescription__visit__appointment__appointment_date',
               '-prescription__visit__appointment__time_slot', '-prescription__visit_id', 'sr_no')


def identity(item):
    if item.medicine_variant_id:
        return ('medicine', item.medicine_variant_id)
    if hasattr(item, 'mix'):
        return ('mix', item.mix.name.casefold(), tuple(sorted(
            (part.medicine_id, part.quantity, part.unit) for part in item.mix.ingredients.all()
        )))
    return None


def availability(item):
    if item.medicine_variant_id:
        v = item.medicine_variant
        if not v.medicine.is_active:
            return 'Medicine unavailable', True
        return ('Out of stock' if not v.stock_qty_base else ''), False
    if not hasattr(item, 'mix'):
        return 'Medicine deleted', True
    missing = []
    for part in item.mix.ingredients.all():
        v = part.medicine
        if not v.medicine.is_active or not v.pack_size or part.unit != v.pack_unit:
            return f'{v.medicine.name} unavailable', True
        if v.stock_qty_base < part.quantity:
            missing.append(v.medicine.name)
    return ('Insufficient stock: ' + ', '.join(missing) if missing else ''), False


def choices(visit, current, selected=None):
    numbers = {item.sr_no for item in current}
    keys = {identity(item) for item in current}
    matched_numbers = {identity(item): item.sr_no for item in current if identity(item) is not None}
    history = earlier_items(visit)
    if selected is not None:
        history = history.filter(pk__in=list(selected))
    for item in history:
        item.source_date = item.prescription.visit.appointment.appointment_date
        item.source_visit_id = item.prescription.visit_id
        item.source_diagnosis = item.prescription.visit.diagnosis or ''
        item.warning, item.unavailable = availability(item)
        key = identity(item)
        if item.sr_no in numbers or (key is not None and key in keys):
            item.warning, item.unavailable = 'Already in this prescription', True
            item.already_added_as = matched_numbers.get(key)
        yield item
        if selected is not None and not item.unavailable:
            numbers.add(item.sr_no)
            keys.add(key)


def history_payload(visit, current):
    """Return the earlier prescription choices grouped by their source visit."""
    groups = {}
    for item in choices(visit, current):
        source_visit = item.prescription.visit
        group = groups.setdefault(source_visit.pk, {
            'id': source_visit.pk,
            'date': source_visit.appointment.appointment_date.isoformat(),
            'diagnosis': source_visit.diagnosis or '',
            'items': [],
        })
        mix_parts = []
        if hasattr(item, 'mix'):
            mix_parts = [{
                'name': part.medicine.medicine.name,
                'quantity': str(part.quantity.normalize()),
                'unit': part.unit,
            } for part in item.mix.ingredients.all()]
        dose = item.dose_display
        dose += f" · {item.days} day{'s' if item.days != 1 else ''}"
        if item.sevan_kaal:
            dose += f' · {item.get_sevan_kaal_display()}'
        if item.anupana:
            dose += f' · {item.anupana}'
        group['items'].append({
            'id': item.pk,
            'number': item.sr_no,
            'name': item.display_name or 'Unavailable medicine',
            'strength': item.medicine_variant.power if item.medicine_variant_id else '',
            'dose': dose,
            'mix_parts': mix_parts,
            'unavailable': bool(item.unavailable),
            'warning': item.warning or '',
            'already_added_as': getattr(item, 'already_added_as', None),
        })
    return {'visits': list(groups.values())}


def continue_items(rx, selected):
    """Caller holds the current visit lock. Never trust submitted doses or serials."""
    ids = {int(value) for value in selected}
    if not ids or any(not 0 < pk < 2**63 for pk in ids):
        raise ValueError('Select earlier items to continue.')
    current = list(editor_items().filter(prescription=rx))
    created, warnings = [], []
    for source in choices(rx.visit, current, ids):
        ids.discard(source.pk)
        if source.warning:
            warnings.append(f'No. {source.sr_no}: {source.warning}')
        if source.unavailable:
            continue
        try:
            with transaction.atomic():
                pos = len(current) + len(created)
                if source.medicine_variant_id:
                    item = PrescriptionItem(
                        prescription=rx, position=pos, continued_from=source,
                        medicine_variant=source.medicine_variant, dosage=source.dosage,
                        days=source.days, sevan_kaal=source.sevan_kaal,
                        anupana=source.anupana, notes=source.notes,
                    )
                    item.set_quantity(source.dose_unit, source.quantity if source.quantity_override else None)
                    item.save()
                else:
                    item = save_mix(
                        rx, None, pos, source.mix.editor_json, tuple(map(doses.number, source.dose_parts)),
                        source.dose_unit, source.days, source.sevan_kaal, source.anupana, source.notes,
                        True, continued_from=source,
                    )
                created.append(item.pk)
        except ValueError as exc:
            warnings.append(f'No. {source.sr_no}: {exc}')
    if ids:
        warnings.append('Some selected items are no longer available.')
    return prepare_editor(editor_items().filter(pk__in=created)), warnings


def medicine_section(items, visit_numbers=None):
    groups = defaultdict(list)
    full = []
    visit = None
    for item in items:
        if item.continued_date and not item.dose_changed:
            if visit_numbers is None and visit is None:
                visit = item.prescription.visit
            source = item.continued_from
            visit_id = source.prescription.visit_id if source else None
            groups[visit_id, item.continued_date].append(item.sr_no)
        else:
            full.append(item)
    labels = []
    if groups and visit_numbers is None:
        from doctor.case_file_views import _ordered_visits
        person = visit.appointment.family_member or visit.patient
        visit_numbers = {pk: n for n, pk in enumerate(_ordered_visits(person).values_list('pk', flat=True), 1)}
    for (visit_id, day), numbers in groups.items():
        serials = ', '.join(map(str, sorted(numbers)))
        number = visit_numbers.get(visit_id)
        date = day.strftime('%d %b %Y')
        if len(groups) == 1:
            source = f'Visit {number} · {date}' if number else date
            labels.append(f'No. {serials} — from {source}')
        else:
            source = f'Visit {number}' if number else date
            labels.append(f'No. {serials} ({source})')
    line = 'Continue ' + ', '.join(labels) if labels else ''
    return line, sorted(full, key=lambda item: item.sr_no)
