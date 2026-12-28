import json
from functools import wraps

from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404, HttpResponseBadRequest, HttpResponseForbidden, JsonResponse
from clinic.print_preferences import case_file_back_settings, paper_defaults, print_offsets
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.utils import timezone
from django.views.decorators.http import require_POST, require_http_methods

from accounts.models import FamilyMember, Patient
from appointment.continuations import medicine_section
from appointment.models import PrescriptionItem, Visit
from . import hashid as _hashid
from .case_file_layout import (
    BODY_BOTTOM_MM, BODY_HEIGHT_MM, BODY_TOP_MM, ENTRY_GAP_MM, FIT_TOLERANCE_MM,
    entry_order_key, layout_page, next_page_spec, page_limits,
)
from .decorators import _redirect_unauthenticated_doctor, _redirect_without_member
from .models import CaseFileEntry, CaseFilePage, InnerMember


def doctor_only_403(view_func):
    """Allow only authenticated doctors; return 403 for billers."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        is_json = (
            request.headers.get('x-requested-with') == 'XMLHttpRequest'
            or 'application/json' in request.headers.get('Accept', '')
            or request.content_type == 'application/json'
        )
        if not request.user.is_authenticated:
            if is_json:
                return JsonResponse({'success': False, 'error': 'Authentication required.'}, status=401)
            return _redirect_unauthenticated_doctor(request)

        try:
            member = InnerMember.objects.get(user=request.user)
        except InnerMember.DoesNotExist:
            if is_json:
                return JsonResponse({'success': False, 'error': 'Access denied.'}, status=403)
            return _redirect_without_member(request)

        if member.role != 'doctor':
            if is_json:
                return JsonResponse({'success': False, 'error': 'Only doctors can access Case Files.'}, status=403)
            return HttpResponseForbidden('Only doctors can access Case Files.')

        return view_func(request, *args, **kwargs)

    return wrapper


def _visit_filter(patient):
    if isinstance(patient, FamilyMember):
        return {'appointment__family_member': patient}
    return {'patient': patient, 'appointment__family_member__isnull': True}


def _case_id(patient):
    return ('f-' if isinstance(patient, FamilyMember) else '') + _hashid.encode_id(patient.pk)


def _completed_visits_qs(patient):
    return (
        Visit.objects.filter(**_visit_filter(patient), prescription__isnull=False)
        .filter(Q(visted_status='completed') | Q(appointment__status='completed'))
    )


def _serialize_visit_for_case_file(visit, visit_no, visit_numbers=None):
    appt = visit.appointment
    appt_date = appt.appointment_date if appt else None
    prescription = visit.prescription

    medicines = []
    all_items = prescription.items.all()
    continuation_line, full_items = medicine_section(all_items, visit_numbers)
    for item in full_items:
        variant = item.medicine_variant
        med = variant.medicine if variant else None
        med_name = item.display_name or 'Medicine'
        med_type = med.medicine_type.name if (med and med.medicine_type) else ''
        power = variant.power if variant else ''
        type_strength = ' · '.join(part for part in (med_type, power) if part)

        timing_label = item.get_sevan_kaal_display() or ''
        anupana = (item.anupana or '').strip()
        if timing_label and anupana:
            timing_anupan = f"{timing_label} · {anupana}"
        else:
            timing_anupan = timing_label or anupana or '—'

        medicines.append({
            'num': item.sr_no,
            'dose_changed': item.dose_changed,
            'name': med_name,
            'type_strength': type_strength,
            'dose': item.dose_display,
            'dose_title': item.dose_title,
            'quantity': item.quantity_display if item.quantity is not None else '',
            'timing_anupan': timing_anupan,
            'duration': f"{item.days}d",
        })

    advice = ' · '.join(
        f"{label}: {', '.join(lines)}"
        for label, lines in (
            ('Take', prescription.pathya_list),
            ('Avoid', prescription.apathya_list),
            ('Lifestyle', [line.strip() for line in prescription.vihar.splitlines() if line.strip()]),
        ) if lines
    )

    therapies = [
        f"{pt.therapy.name} ({pt.total_sessions} sessions)"
        for pt in prescription.therapies.all()
        if pt.status != 'cancelled' and pt.therapy_id
    ]
    therapy_line = ' · '.join(therapies)

    entry = getattr(visit, 'case_file_entry', None)
    page_number = entry.page.page_number if entry else None

    return {
        'id': visit.id,
        'hid': _hashid.encode_id(visit.id),
        'visit_no': visit_no,
        'date_iso': appt_date.isoformat() if appt_date else '',
        'date_display': appt_date.strftime('%d %b %Y') if appt_date else '—',
        'symptoms': (visit.symptoms or '').strip(),
        'diagnosis': (visit.diagnosis or '').strip(),
        'advice': advice,
        'next_visit': visit.next_visit_date.strftime('%d %b %Y') if visit.next_visit_date else '',
        'has_quantity': any(med['quantity'] for med in medicines),
        'medicine_count': len(all_items),
        'continuation_line': continuation_line,
        'medicines': medicines,
        'therapy_line': therapy_line,
        'page_number': page_number,
        'view_url': reverse('appointment:prescription', args=[_hashid.encode_id(visit.id)]),
        'print_url': reverse('appointment:print_prescription', args=[_hashid.encode_id(visit.id)]),
    }


@never_cache
@doctor_only_403
def case_file_list(request):
    search = request.GET.get('search', '').strip()

    patients = []
    for family in (False, True):
        owner = 'family_member' if family else 'patient'
        key = 'appointment__family_member' if family else 'patient'
        visits = Visit.objects.filter(**{key: OuterRef('pk')}, prescription__isnull=False)
        if not family:
            visits = visits.filter(appointment__family_member__isnull=True)
        completed = visits.filter(Q(visted_status='completed') | Q(appointment__status='completed'))
        placed = CaseFileEntry.objects.filter(
            **{'page__' + owner: OuterRef('pk')}, visit__prescription__isnull=False,
        ).filter(Q(visit__visted_status='completed') | Q(visit__appointment__status='completed'))
        if family:
            people = FamilyMember.objects.select_related('patient__user').exclude(patient__user__innermember__isnull=False)
            match = Q(name__icontains=search) | Q(patient__phone__icontains=search)
        else:
            people = Patient.objects.select_related('user').exclude(user__innermember__isnull=False)
            match = Q(user__first_name__icontains=search) | Q(user__last_name__icontains=search) | Q(user__username__icontains=search)
        if search:
            people = people.filter(match | Q(case_no__icontains=search) | Q(phone__icontains=search))
        for person in people.annotate(
            completed_visits_count=Coalesce(Subquery(completed.order_by().values(key).annotate(c=Count('id')).values('c')), 0),
            placed_visits_count=Coalesce(Subquery(placed.order_by().values('page__' + owner).annotate(c=Count('id')).values('c')), 0),
            pages_count=Count('case_file_pages', distinct=True),
            last_updated=Max('case_file_pages__updated_at'),
        ):
            person.case_id = _case_id(person)
            person.display_name = person.name if family else person.user.get_full_name() or person.user.username
            patients.append(person)
    patients.sort(key=lambda person: person.display_name.casefold())
    paginator = Paginator(patients, 12)
    page_obj = paginator.get_page(request.GET.get('page'))

    for patient in page_obj:
        patient.unplaced_count = max(patient.completed_visits_count - patient.placed_visits_count, 0)

    return render(request, 'doctor/case_file_list.html', {
        'patients': page_obj,
        'page_obj': page_obj,
        'search': search,
    })


def _case_patient(hid, lock=False):
    family = hid.startswith('f-')
    try:
        patient_id = _hashid.decode_hash(hid.removeprefix('f-'))
    except ValueError:
        raise Http404('Patient not found')

    people = FamilyMember.objects.select_related('patient__user') if family else Patient.objects.select_related('user')
    return get_object_or_404(people.select_for_update() if lock else people, pk=patient_id)


def _ordered_visits(patient):
    return _completed_visits_qs(patient).order_by('appointment__appointment_date', 'appointment__time_slot', 'id')


def _case_visits(patient, visit_ids=None):
    visits = _ordered_visits(patient)
    numbers = {}
    if visit_ids is not None:
        if not visit_ids:
            return []
        # Numbering is patient-wide even when only one page is requested.
        numbers = {pk: n for n, pk in enumerate(visits.values_list('pk', flat=True), 1)}
        visits = visits.filter(pk__in=visit_ids)
    visits = visits.select_related('appointment', 'prescription', 'case_file_entry__page').prefetch_related(
        'prescription__items__continued_from__prescription',
        'prescription__items__medicine_variant__medicine__medicine_type',
        'prescription__items__mix__ingredients__medicine__medicine',
        'prescription__therapies__therapy',
    )
    if visit_ids is None:
        numbers = {visit.pk: n for n, visit in enumerate(visits, 1)}
    visit_by_id = {visit.pk: visit for visit in visits}
    serialized = [_serialize_visit_for_case_file(visit, numbers[visit.pk], numbers) for visit in visits]
    entry_by_id = {}
    for box in serialized:
        entry = getattr(visit_by_id[box['id']], 'case_file_entry', None)
        entry_by_id[box['id']] = entry
        box['printed_at'] = getattr(entry, 'printed_at', None)
        box['printed_top_mm'] = getattr(entry, 'printed_top_mm', None)
        box['printed_bottom_mm'] = getattr(entry, 'printed_bottom_mm', None)
        box['measured_height_mm'] = getattr(entry, 'measured_height_mm', None)
        box['printed_body_top_mm'] = (entry.printed_top_mm - BODY_TOP_MM) if entry and entry.printed_top_mm is not None else None
        box['printed_height_mm'] = (entry.printed_bottom_mm - entry.printed_top_mm) if entry and entry.printed_top_mm is not None and entry.printed_bottom_mm is not None else None
    order = {box['id']: index for index, box in enumerate(serialized)}
    return sorted(serialized, key=lambda box: (
        box['page_number'] or 0,
        entry_order_key(entry_by_id[box['id']])
        if entry_by_id[box['id']] is not None
        else (2, 0, 0, 1, 0, False, '', False, '', order[box['id']]),
    ))


@never_cache
@doctor_only_403
@require_http_methods(['GET'])
def case_file_visits(request, hid):
    visits = _ordered_visits(_case_patient(hid))
    rows = {}
    for number, (pk, day, diagnosis) in enumerate(visits.values_list(
        'pk', 'appointment__appointment_date', 'diagnosis',
    ), 1):
        key = _hashid.encode_id(pk)
        rows[pk] = {
            'id': pk, 'visit_no': number, 'date_iso': day.isoformat() if day else '',
            'date_display': day.strftime('%d %b %Y') if day else '—',
            'diagnosis': (diagnosis or '').strip(), 'medicines': [],
            'view_url': reverse('appointment:prescription', args=[key]),
            'print_url': reverse('appointment:print_prescription', args=[key]),
        }
    items = PrescriptionItem.objects.filter(prescription__visit_id__in=rows.keys())
    for item in items.select_related('prescription', 'medicine_variant__medicine', 'mix'):
        rows[item.prescription.visit_id]['medicines'].append(item.display_name or 'Medicine')
    return JsonResponse({'visits': list(reversed(rows.values()))})


@never_cache
@doctor_only_403
@require_http_methods(['GET'])
def case_file_boxes(request, hid):
    patient = _case_patient(hid)
    try:
        ids = {int(value) for value in request.GET.get('ids', '').split(',')}
    except ValueError:
        raise Http404
    if len(ids) > 30 or any(pk <= 0 or pk >= 2**63 for pk in ids):
        raise Http404
    boxes = _case_visits(patient, ids)
    if len(boxes) != len(ids):
        raise Http404
    return render(request, 'doctor/partials/case_file_boxes.html', {'boxes': boxes})


def _page_data(patient, back_settings=None):
    pages = patient.case_file_pages.prefetch_related('entries').annotate(
        last_visit_edit=Max("entries__visit__updated_at"),
        last_prescription_edit=Max("entries__visit__prescription__updated_at"),
        last_item_edit=Max('entries__visit__prescription__items__updated_at'),
        last_therapy_edit=Max('entries__visit__prescription__therapies__updated_at'),
    ).order_by('page_number')
    result = []
    for page in pages:
        layout = layout_page(page, back_settings=back_settings)
        entries_by_id = {entry.pk: entry for entry in page.entries.all()}
        entries = [entries_by_id[item.entry_id] for item in layout.entries]
        printed = page.last_printed_at
        changes = [page.last_visit_edit, page.last_prescription_edit, page.last_item_edit, page.last_therapy_edit]
        changes.extend(entry.added_at for entry in entries)
        changed = bool(printed and any(stamp and stamp > printed for stamp in changes))
        layout_dict = layout.to_dict()
        result.append({
            'page_number': page.page_number,
            'sheet_number': page.sheet_number,
            'side': page.side,
            'is_legacy': page.is_legacy,
            'side_label': page.side_label,
            'visit_ids': [entry.visit_id for entry in entries],
            'printed_ids': [entry.visit_id for entry in entries if entry.printed_at],
            'printed_dates': {entry.visit_id: timezone.localtime(entry.printed_at).strftime('%d %b') for entry in entries if entry.printed_at},
            'printed_until_mm': layout_dict['printed_until_mm'],
            'layout': layout_dict,
            'letterhead_printed': page.letterhead_printed,
            'print_url': reverse('case_files:print_page', args=[_case_id(patient), page.page_number]),
            'changed': changed,
            'badge': 'Changed after printing – reprint page' if changed else (
                timezone.localtime(printed).strftime('Printed %d %b') if printed else ''
            ),
        })
    return result


def _letterhead(patient):
    today = timezone.localdate()
    dob = patient.dob
    age = None
    if dob and dob <= today:
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    latest = Visit.objects.filter(**_visit_filter(patient)).order_by(
        '-appointment__appointment_date', '-appointment__time_slot', '-pk'
    ).values_list('weight_kg', flat=True).first()
    return {
        'patient': patient,
        'patient_hid': _case_id(patient),
        'patient_name': patient.name if isinstance(patient, FamilyMember) else patient.user.get_full_name() or patient.user.username,
        'print_date': today,
        'age': age,
        'weight': latest,
    }


@never_cache
@doctor_only_403
@require_http_methods(['GET', 'POST'])
def case_file_print(request, hid, page_number=None):
    patient = _case_patient(hid)
    back_settings = case_file_back_settings(request)
    pages = patient.case_file_pages.order_by('page_number')
    total = pages.aggregate(last=Max('page_number'))['last'] or 0
    if page_number is not None:
        pages = pages.filter(page_number=page_number)
    numbers = list(pages.values_list('page_number', flat=True))
    if not numbers:
        raise Http404('Case File page not found')
    selected_page = pages.first()
    enforce_front_first = request.method == 'POST' or request.GET.get('mode') == 'new'
    if enforce_front_first and page_number is not None and selected_page.side == CaseFilePage.SIDE_BACK and not selected_page.is_legacy:
        front_page = patient.case_file_pages.filter(
            sheet_number=selected_page.sheet_number, side=CaseFilePage.SIDE_FRONT,
        ).first()
        front_printed = bool(front_page and (
            front_page.last_printed_at or front_page.letterhead_printed
            or front_page.entries.filter(printed_at__isnull=False).exists()
        ))
        if not front_printed:
            return HttpResponseBadRequest(
                f"Print Sheet {selected_page.sheet_number} · Front before its back side."
            )

    def _parse_heights(raw):
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        parsed = {}
        for k, v in data.items():
            try:
                pk, h = int(k), float(v)
            except (TypeError, ValueError, OverflowError):
                return None
            if pk <= 0 or h < 0 or h > BODY_HEIGHT_MM * 4:
                return None
            parsed[pk] = h
        return parsed

    if request.method == 'POST':
        action = request.POST.get('action', '')
        heights = _parse_heights(request.POST.get('heights'))
        if heights is None:
            return JsonResponse({'success': False}, status=400)

        if action == 'measure':
            changed = False
            for number in numbers:
                page = pages.get(page_number=number)
                for entry in page.entries.all():
                    if entry.visit_id in heights and not entry.printed_at:
                        h = heights[entry.visit_id]
                        if entry.measured_height_mm is None or abs(entry.measured_height_mm - h) > 0.05:
                            entry.measured_height_mm = h
                            entry.save(update_fields=['measured_height_mm'])
                            changed = True
            target_page = pages.get(page_number=numbers[0])
            layout = layout_page(target_page, back_settings=back_settings)
            return JsonResponse({
                'success': True,
                'changed': changed,
                'layout': layout.to_dict(),
                'pages': _page_data(patient, back_settings=back_settings),
            })

        printed = timezone.now()
        preprinted = request.POST.get('letterhead') == '1'
        try:
            positions = json.loads(request.POST.get('positions', '[]'))
        except (TypeError, ValueError):
            return JsonResponse({'success': False}, status=400)
        by_id = {}
        new_only = request.POST.get('mode') == 'new'
        for row in positions:
            if not isinstance(row, dict):
                return JsonResponse({'success': False}, status=400)
            try:
                pk, top, bottom = int(row['id']), float(row['top']), float(row['bottom'])
                target_number = int(row.get('page', page_number or numbers[0]))
            except (KeyError, TypeError, ValueError, OverflowError):
                return JsonResponse({'success': False}, status=400)
            if top < 0 or bottom < top or target_number < 1:
                return JsonResponse({'success': False}, status=400)
            if target_number not in numbers and not (new_only and target_number == total + 1):
                return JsonResponse({'success': False}, status=400)
            by_id[pk] = {'top': top, 'bottom': bottom, 'page': target_number}
            if pk not in heights:
                heights[pk] = bottom - top

        snapshots = []
        touched = {}
        for number in numbers:
            page = pages.get(page_number=number)
            page_entries = list(page.entries.all())
            entry_by_visit = {e.visit_id: e for e in page_entries}
            if any(vid not in by_id for vid in entry_by_visit):
                return JsonResponse({'success': False}, status=400)

            layout = layout_page(page, entry_heights=heights, back_settings=back_settings)
            new_items = layout.new_entries
            overflows_new = new_only and bool(new_items) and not layout.fits(new_items)

            if overflows_new:
                target_number, target_sheet, target_side = next_page_spec(patient.case_file_pages.all())
                target, _ = patient.case_file_pages.get_or_create(
                    page_number=target_number,
                    defaults={
                        'created_by': request.user,
                        'sheet_number': target_sheet,
                        'side': target_side,
                        'is_legacy': False,
                    },
                )
                cursor, _, _ = page_limits(target, back_settings=back_settings)
                for item in new_items:
                    entry = entry_by_visit[item.visit_id]
                    h = item.height_mm
                    entry.page = target
                    entry.printed_at = printed
                    entry.printed_top_mm = cursor
                    entry.printed_bottom_mm = cursor + h
                    entry.measured_height_mm = h
                    entry.save(update_fields=[
                        'page', 'printed_at', 'printed_top_mm', 'printed_bottom_mm', 'measured_height_mm',
                    ])
                    state = touched.setdefault(target.pk, [target, 0.0, []])
                    state[1] = max(state[1], cursor + h)
                    state[2].append(entry.visit_id)
                    cursor = cursor + h + ENTRY_GAP_MM
                if layout.printed_until_mm is not None:
                    page.printed_until_mm = layout.printed_until_mm
                page.last_printed_at = printed
                page.letterhead_printed = True
                page.save(update_fields=['printed_until_mm', 'last_printed_at', 'letterhead_printed', 'updated_at'])
                snapshots.append({'number': number, 'visit_ids': [e.visit_id for e in page_entries]})
                continue

            extent = layout.printed_until_mm or 0.0
            for item in layout.entries:
                entry = entry_by_visit[item.visit_id]
                if not (new_only and entry.printed_at):
                    entry.printed_at = printed
                    entry.printed_top_mm = item.top_mm
                    entry.printed_bottom_mm = item.bottom_mm
                    entry.measured_height_mm = item.height_mm
                    entry.save(update_fields=[
                        'printed_at', 'printed_top_mm', 'printed_bottom_mm', 'measured_height_mm',
                    ])
                elif entry.measured_height_mm is None:
                    entry.measured_height_mm = item.height_mm
                    entry.save(update_fields=['measured_height_mm'])
                extent = max(extent, item.bottom_mm)

            page.printed_until_mm = extent if layout.entries else None
            page.last_printed_at = printed
            page.letterhead_printed = True
            page.save(update_fields=['printed_until_mm', 'last_printed_at', 'letterhead_printed', 'updated_at'])
            snapshots.append({'number': number, 'visit_ids': [e.visit_id for e in page_entries]})

        for target_page, extent, visit_ids in touched.values():
            target_page.printed_until_mm = max(target_page.printed_until_mm or 0.0, extent)
            target_page.last_printed_at = printed
            target_page.letterhead_printed = True
            target_page.save(update_fields=['printed_until_mm', 'last_printed_at', 'letterhead_printed', 'updated_at'])
        return JsonResponse({
            'numbers': numbers,
            'badge': timezone.localtime(printed).strftime('Printed %d %b'),
            'snapshots': snapshots,
            'letterhead_printed': preprinted,
            'pages': _page_data(patient, back_settings=back_settings),
        })

    new_only = page_number is not None and request.GET.get('mode') == 'new'
    all_boxes = {number: [] for number in numbers}
    for visit in _case_visits(patient):
        if visit['page_number'] in all_boxes:
            all_boxes[visit['page_number']].append(visit)

    sheets = []
    sheet_items = []
    layout_dict = None
    is_new_sheet = False
    fits_on_page = True
    printed_label = ''
    print_page_obj = pages.first() if page_number is not None else None
    all_pages_list = list(patient.case_file_pages.order_by('page_number'))
    next_num, next_sheet, next_side = next_page_spec(all_pages_list)

    if new_only and print_page_obj is not None:
        layout = layout_page(print_page_obj, back_settings=back_settings)
        layout_dict = layout.to_dict()
        by_visit = layout.by_visit_id()
        page_boxes = all_boxes.get(page_number, [])
        for box in page_boxes:
            item = by_visit.get(box['id'])
            if item:
                box['computed_top_mm'] = round(item.top_mm, 3)
                box['computed_body_top_mm'] = round(item.body_top_mm, 3)
                box['computed_bottom_mm'] = round(item.bottom_mm, 3)
                box['computed_height_mm'] = round(item.height_mm, 3)
        page_boxes.sort(key=lambda b: b.get('computed_top_mm', float('inf')))
        printed_label = next((
            f"{box['date_display'][:6].strip()} · Visit {box['visit_no']}"
            for box in sorted(page_boxes, key=lambda item: item.get('computed_bottom_mm') or 0, reverse=True)
            if box.get('printed_at')
        ), '')

        new_items = layout.new_entries
        fits_on_page = layout.fits(new_items) if new_items else layout.fits()
        if layout.has_all_heights and not fits_on_page:
            is_new_sheet = True
            next_is_back = next_side == 'back'
            if next_is_back:
                origin_top = back_settings['top_mm']
                origin_bottom = back_settings['bottom_mm']
                origin_side = back_settings['side_mm']
            else:
                origin_top = BODY_TOP_MM
                origin_bottom = BODY_BOTTOM_MM
                origin_side = back_settings['side_mm']
            new_boxes = []
            cursor = origin_top
            for box in page_boxes:
                if box.get('printed_at'):
                    continue
                h = box.get('computed_height_mm') or 0.0
                box['computed_top_mm'] = round(cursor, 3)
                box['computed_body_top_mm'] = round(cursor - origin_top, 3)
                box['computed_bottom_mm'] = round(cursor + h, 3)
                new_boxes.append(box)
                cursor += h + ENTRY_GAP_MM
            sheets.append((next_num, new_boxes))
            sheet_items.append({
                'number': next_num,
                'sheet_number': next_sheet,
                'side': next_side,
                'is_back': next_is_back,
                'is_legacy': False,
                'body_top_mm': origin_top,
                'body_bottom_mm': origin_bottom,
                'body_side_mm': origin_side,
                'boxes': new_boxes,
            })
        else:
            is_back = print_page_obj.side == 'back' and not print_page_obj.is_legacy
            sheets.append((page_number, page_boxes))
            sheet_items.append({
                'number': page_number,
                'sheet_number': print_page_obj.sheet_number,
                'side': print_page_obj.side,
                'is_back': is_back,
                'is_legacy': print_page_obj.is_legacy,
                'body_top_mm': layout.body_top_mm,
                'body_bottom_mm': layout.body_bottom_mm,
                'body_side_mm': layout.body_side_mm,
                'boxes': page_boxes,
            })
    else:
        for number in numbers:
            page_obj = pages.get(page_number=number)
            layout = layout_page(page_obj, back_settings=back_settings)
            if page_number is not None:
                layout_dict = layout.to_dict()
            by_visit = layout.by_visit_id()
            page_boxes = all_boxes.get(number, [])
            for box in page_boxes:
                item = by_visit.get(box['id'])
                if item:
                    box['computed_top_mm'] = round(item.top_mm, 3)
                    box['computed_body_top_mm'] = round(item.body_top_mm, 3)
                    box['computed_bottom_mm'] = round(item.bottom_mm, 3)
                    box['computed_height_mm'] = round(item.height_mm, 3)
            page_boxes.sort(key=lambda b: b.get('computed_top_mm', float('inf')))
            is_back = page_obj.side == 'back' and not page_obj.is_legacy
            sheets.append((number, page_boxes))
            sheet_items.append({
                'number': number,
                'sheet_number': page_obj.sheet_number,
                'side': page_obj.side,
                'is_back': is_back,
                'is_legacy': page_obj.is_legacy,
                'body_top_mm': layout.body_top_mm,
                'body_bottom_mm': layout.body_bottom_mm,
                'body_side_mm': layout.body_side_mm,
                'boxes': page_boxes,
            })

    flip_instruction = ''
    if new_only and sheet_items and sheet_items[0]['is_back']:
        back_item = sheet_items[0]
        front_page = patient.case_file_pages.filter(
            sheet_number=back_item['sheet_number'], side=CaseFilePage.SIDE_FRONT,
        ).first()
        front_printed = bool(front_page and (
            front_page.last_printed_at or front_page.letterhead_printed
            or front_page.entries.filter(printed_at__isnull=False).exists()
        ))
        if front_printed:
            printed_side, edge = back_settings['flip'].split('-', 1)
            flip_instruction = (
                f"Flip sheet {back_item['sheet_number']} and put it back – "
                f"printed side {printed_side}, {edge} edge first."
            )
    offsets = print_offsets(request)
    return render(request, 'doctor/case_file_print.html', {
        **_letterhead(patient),
        'page_number': page_number,
        'whole_file': page_number is None,
        'preprinted': 'case_file' in paper_defaults(request),
        'new_only': new_only,
        'is_new_sheet': is_new_sheet,
        'fits_on_page': fits_on_page,
        'layout_data': layout_dict,
        'print_page_state': print_page_obj,
        'printed_label': printed_label,
        'offset_x': offsets['x'],
        'offset_y': offsets['y'],
        'back_offset_x': offsets['back_x'],
        'back_offset_y': offsets['back_y'],
        'flip_instruction': flip_instruction,
        'back_settings': back_settings,
        'sheets': sheets,
        'sheet_items': sheet_items,
        'total_pages': max(total, next_num) if is_new_sheet else total,
        'source_page_number': page_number,
        'next_page_number': next_num,
        'entry_gap_mm': ENTRY_GAP_MM,
    })


@never_cache
@doctor_only_403
def case_file_builder(request, hid):
    patient = _case_patient(hid)
    back_settings = case_file_back_settings(request)
    pages_data = _page_data(patient, back_settings=back_settings)
    visits = _ordered_visits(patient)
    visit_count = visits.count()
    last_visit_date = visits.order_by(
        '-appointment__appointment_date', '-appointment__time_slot', '-pk',
    ).values_list('appointment__appointment_date', flat=True).first()
    printed_count = CaseFileEntry.objects.filter(
        page__in=patient.case_file_pages.all(), printed_at__isnull=False,
    ).count()
    active_page_number = pages_data[0]['page_number'] if pages_data else 1
    initial_boxes = _case_visits(patient, pages_data[0]['visit_ids'] if pages_data else [])

    return render(request, 'doctor/case_file_builder.html', {
        **_letterhead(patient),
        'pages_data': pages_data,
        'active_page_number': active_page_number,
        'initial_boxes': initial_boxes,
        'pages_json': pages_data,
        'sheet_count': max((page['sheet_number'] for page in pages_data), default=0),
        'sides_used': sum(bool(page['visit_ids']) for page in pages_data),
        'visit_count': visit_count,
        'last_visit_date': last_visit_date,
        'printed_count': printed_count,
        'not_printed_count': max(visit_count - printed_count, 0),
        'back_settings': back_settings,
        'entry_gap_mm': ENTRY_GAP_MM,
        'save_url': reverse('case_files:save', args=[_case_id(patient)]),
    })


@never_cache
@doctor_only_403
@require_POST
@transaction.atomic
def case_file_save(request, hid):
    def error(message):
        return JsonResponse({'success': False, 'error': message}, status=400)

    try:
        payload = json.loads(request.body)
    except ValueError:
        return error('Invalid JSON payload.')
    if not isinstance(payload, dict) or not isinstance(payload.get('visit_ids'), list):
        return error('visit_ids must be a list.')
    try:
        raw_visit_ids = [int(vid) for vid in payload['visit_ids']]
        ordered_visit_ids = list(dict.fromkeys(raw_visit_ids))
        visit_ids = set(ordered_visit_ids)
        number = payload.get('page_number')
        number = None if number in ('new', None, '') else int(number)
        moving = 'move_from' in payload
        if moving:
            source_number = int(payload['move_from'])
            moved_id = int(payload['move_visit_id'])
            if source_number < 1 or moved_id not in visit_ids:
                return error('Invalid move.')
    except (KeyError, TypeError, ValueError, OverflowError):
        return error('Invalid page or visit ID.')

    # Serialize changes even when there is no page yet to lock.
    patient = _case_patient(hid, lock=True)
    pages = patient.case_file_pages
    if number is None:
        number = (pages.aggregate(last=Max('page_number'))['last'] or 0) + 1
    if number < 1 or (moving and source_number == number):
        return error('Invalid page number.')

    # The builder measures the rendered boxes, including wrapped text and margins.
    fraction = payload.get('used_fraction', 0)
    if type(fraction) not in (int, float) or not 0 <= fraction <= 1:
        return error(f'Not enough space on Page {number}')
    if visit_ids and _completed_visits_qs(patient).filter(pk__in=visit_ids).count() != len(visit_ids):
        return error('All visits must belong to this patient and be completed with a prescription.')

    page = pages.filter(page_number=number).first()
    if page and page.entries.filter(printed_at__isnull=False).exists():
        old_printed = set(page.entries.filter(printed_at__isnull=False).values_list('visit_id', flat=True))
        if not old_printed.issubset(visit_ids):
            return error('Printed entries are locked. Unlock the page before changing it.')
    current = set(page.entries.values_list('visit_id', flat=True)) if page else set()
    if 'expected_ids' in payload:
        expected = payload['expected_ids']
        if not isinstance(expected, list) or not all(type(pk) is int for pk in expected):
            return error('Invalid expected visits.')
        if current != set(expected) or not current.issubset(visit_ids):
            return error(f'Page {number} changed. Reload the builder and try again.')
    additions = visit_ids - current
    source = None
    if moving:
        # A move must never overwrite a destination changed since the fit check.
        if current != visit_ids - {moved_id}:
            return error(f'Page {number} changed. Reload the builder and try again.')
        source = pages.filter(page_number=source_number).first()
        if source and source.entries.filter(visit_id=moved_id, printed_at__isnull=False).exists():
            return error('Printed entries are locked. Unlock the page before moving them.')

    conflicts = CaseFileEntry.objects.filter(visit_id__in=additions)
    if source:
        conflicts = conflicts.exclude(page=source, visit_id=moved_id)
    conflict = conflicts.select_related('page').first()
    if conflict:
        return error(f'Visit is already on Page {conflict.page.page_number}.')

    back_settings = case_file_back_settings(request)
    deleted = False
    if not visit_ids:
        if page:
            if page.side == CaseFilePage.SIDE_FRONT and not page.is_legacy:
                pages.filter(sheet_number=page.sheet_number).delete()
                deleted = True
            elif page.side != CaseFilePage.SIDE_BACK:
                page.delete()
                deleted = True
    else:
        if not page:
            _, sheet_num, side = next_page_spec(pages.filter(page_number__lt=number))
            page = pages.create(
                page_number=number,
                sheet_number=sheet_num,
                side=side,
                is_legacy=False,
                created_by=request.user,
            )
        if page.side == CaseFilePage.SIDE_FRONT and not page.is_legacy:
            pages.get_or_create(
                sheet_number=page.sheet_number,
                side=CaseFilePage.SIDE_BACK,
                defaults={
                    'page_number': page.page_number + 1,
                    'is_legacy': False,
                    'created_by': request.user,
                },
            )
        if current - visit_ids:
            page.entries.filter(visit_id__in=current - visit_ids).delete()
        if source and source.entries.filter(visit_id=moved_id).update(page=page):
            additions.remove(moved_id)
            source.save(update_fields=['updated_at'])
        CaseFileEntry.objects.bulk_create(
            CaseFileEntry(page=page, visit_id=vid) for vid in additions
        )
        unprinted = {
            e.visit_id: e for e in page.entries.filter(printed_at__isnull=True)
        }
        to_update = []
        pos = 0
        for vid in ordered_visit_ids:
            entry = unprinted.get(vid)
            if entry is not None:
                if entry.position != pos:
                    entry.position = pos
                    to_update.append(entry)
                pos += 1
        if to_update:
            CaseFileEntry.objects.bulk_update(to_update, ['position'])
        if current != visit_ids or to_update:
            page.save(update_fields=['updated_at'])

    result = _page_data(patient, back_settings=back_settings)
    active = number if visit_ids else (result[0]['page_number'] if result else 1)
    return JsonResponse({
        'success': True, 'deleted': deleted,
        'active_page_number': active, 'pages': result,
    })


@never_cache
@doctor_only_403
@require_POST
@transaction.atomic
def case_file_unlock(request, hid, page_number):
    patient = _case_patient(hid, lock=True)
    back_settings = case_file_back_settings(request)
    page = get_object_or_404(patient.case_file_pages, page_number=page_number)
    page.entries.update(
        printed_at=None,
        printed_top_mm=None,
        printed_bottom_mm=None,
        measured_height_mm=None,
        position=None,
    )
    page.printed_until_mm = None
    page.letterhead_printed = False
    page.last_printed_at = None
    page.save(update_fields=['printed_until_mm', 'letterhead_printed', 'last_printed_at', 'updated_at'])
    return JsonResponse({'success': True, 'pages': _page_data(patient, back_settings=back_settings)})
