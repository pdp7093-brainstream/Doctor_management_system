import json
from functools import wraps

from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max, OuterRef, Q, Subquery, IntegerField, Value
from django.db.models.functions import Coalesce
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.utils import timezone
from django.views.decorators.http import require_POST, require_http_methods

from accounts.models import Patient
from appointment.models import Visit, parse_dosage
from . import hashid as _hashid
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


def _completed_visits_qs(patient):
    return (
        Visit.objects.filter(patient=patient, prescription__isnull=False)
        .filter(Q(visted_status='completed') | Q(appointment__status='completed'))
    )


def _serialize_visit_for_case_file(visit, visit_no):
    appt = visit.appointment
    appt_date = appt.appointment_date if appt else None
    prescription = visit.prescription

    medicines = []
    for idx, item in enumerate(prescription.items.all(), start=1):
        variant = item.medicine_variant
        med = variant.medicine if variant else None
        med_name = med.name if med else 'Medicine'
        med_type = med.medicine_type.name if (med and med.medicine_type) else ''
        power = variant.power if variant else ''
        type_strength = ' · '.join(part for part in (med_type, power) if part)

        morning, afternoon, evening, night, _meal = parse_dosage(item.dosage)
        dose = f"{morning}-{afternoon}-{evening}-{night}"

        timing_label = item.get_sevan_kaal_display() or ''
        anupana = (item.anupana or '').strip()
        if timing_label and anupana:
            timing_anupan = f"{timing_label} · {anupana}"
        else:
            timing_anupan = timing_label or anupana or '—'

        medicines.append({
            'num': idx,
            'name': med_name,
            'type_strength': type_strength,
            'dose': dose,
            'timing_anupan': timing_anupan,
            'duration': f"{item.days}d",
        })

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
        'medicine_count': len(medicines),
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

    completed_count_sq = (
        Visit.objects.filter(patient=OuterRef('pk'), prescription__isnull=False)
        .filter(Q(visted_status='completed') | Q(appointment__status='completed'))
        .values('patient')
        .annotate(c=Count('id'))
        .values('c')[:1]
    )
    placed_count_sq = (
        CaseFileEntry.objects.filter(
            page__patient=OuterRef('pk'),
            visit__prescription__isnull=False,
        )
        .filter(Q(visit__visted_status='completed') | Q(visit__appointment__status='completed'))
        .values('page__patient')
        .annotate(c=Count('id'))
        .values('c')[:1]
    )

    patients = (
        Patient.objects.select_related('user')
        .exclude(user__innermember__isnull=False)
        .annotate(
            completed_visits_count=Coalesce(Subquery(completed_count_sq, output_field=IntegerField()), Value(0)),
            placed_visits_count=Coalesce(Subquery(placed_count_sq, output_field=IntegerField()), Value(0)),
            pages_count=Count('case_file_pages', distinct=True),
            last_updated=Max('case_file_pages__updated_at'),
        )
        .order_by('user__first_name', 'user__last_name', 'id')
    )

    if search:
        patients = patients.filter(
            Q(case_no__icontains=search)
            | Q(user__first_name__icontains=search)
            | Q(user__last_name__icontains=search)
            | Q(user__username__icontains=search)
            | Q(phone__icontains=search)
        )

    paginator = Paginator(patients, 12)
    page_obj = paginator.get_page(request.GET.get('page'))

    for patient in page_obj:
        patient.unplaced_count = max(patient.completed_visits_count - patient.placed_visits_count, 0)

    return render(request, 'doctor/case_file_list.html', {
        'patients': page_obj,
        'page_obj': page_obj,
        'search': search,
    })


def _case_patient(hid):
    try:
        patient_id = _hashid.decode_hash(hid)
    except ValueError:
        raise Http404('Patient not found')

    return get_object_or_404(Patient.objects.select_related('user'), pk=patient_id)


def _case_visits(patient):
    visits_oldest_first = list(
        _completed_visits_qs(patient)
        .select_related('appointment', 'appointment__family_member', 'prescription', 'case_file_entry__page')
        .prefetch_related(
            'prescription__items__medicine_variant__medicine__medicine_type',
            'prescription__therapies__therapy',
        )
        .order_by('appointment__appointment_date', 'appointment__time_slot', 'id')
    )

    return [
        _serialize_visit_for_case_file(visit, idx)
        for idx, visit in enumerate(visits_oldest_first, start=1)
    ]


def _page_data(patient):
    pages = patient.case_file_pages.prefetch_related('entries').annotate(
        last_visit_edit=Max("entries__visit__updated_at"),
        last_prescription_edit=Max("entries__visit__prescription__updated_at"),
        last_item_edit=Max('entries__visit__prescription__items__updated_at'),
        last_therapy_edit=Max('entries__visit__prescription__therapies__updated_at'),
    ).order_by('page_number')
    result = []
    for page in pages:
        entries = list(page.entries.all())
        printed = page.last_printed_at
        changes = [page.updated_at, page.last_visit_edit, page.last_prescription_edit, page.last_item_edit, page.last_therapy_edit]
        changes.extend(entry.added_at for entry in entries)
        changed = bool(printed and any(stamp and stamp > printed for stamp in changes))
        result.append({
            'page_number': page.page_number,
            'visit_ids': [entry.visit_id for entry in entries],
            'print_url': reverse('case_files:print_page', args=[_hashid.encode_id(patient.pk), page.page_number]),
            'changed': changed,
            'badge': 'Changed since last print' if changed else (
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
    latest = Visit.objects.filter(patient=patient, appointment__family_member__isnull=True).order_by(
        '-appointment__appointment_date', '-appointment__time_slot', '-pk'
    ).values_list('weight_kg', flat=True).first()
    return {
        'patient': patient,
        'patient_hid': _hashid.encode_id(patient.pk),
        'patient_name': patient.user.get_full_name() or patient.user.username,
        'print_date': today,
        'age': age,
        'weight': latest,
    }


@never_cache
@doctor_only_403
@require_http_methods(['GET', 'POST'])
def case_file_print(request, hid, page_number=None):
    patient = _case_patient(hid)
    pages = patient.case_file_pages.order_by('page_number')
    total = pages.count()
    if page_number is not None:
        pages = pages.filter(page_number=page_number)
    numbers = list(pages.values_list('page_number', flat=True))
    if not numbers:
        raise Http404('Case File page not found')
    if request.method == 'POST':
        printed = timezone.now()
        pages.update(last_printed_at=printed)
        return JsonResponse({'numbers': numbers, 'badge': timezone.localtime(printed).strftime('Printed %d %b')})

    boxes = {number: [] for number in numbers}
    for visit in _case_visits(patient):
        if visit['page_number'] in boxes:
            boxes[visit['page_number']].append(visit)

    return render(request, 'doctor/case_file_print.html', {
        **_letterhead(patient),
        'whole_file': page_number is None,
        'sheets': boxes.items(),
        'total_pages': total,
    })


@never_cache
@doctor_only_403
def case_file_builder(request, hid):
    patient = _case_patient(hid)
    visits_serialized = _case_visits(patient)
    visits_newest_first = list(reversed(visits_serialized))
    visits_by_id = {str(v['id']): v for v in visits_serialized}

    pages_data = _page_data(patient)
    active_page_number = pages_data[0]['page_number'] if pages_data else 1
    initial_boxes = [
        visits_by_id[str(vid)]
        for vid in (pages_data[0]['visit_ids'] if pages_data else [])
        if str(vid) in visits_by_id
    ]

    return render(request, 'doctor/case_file_builder.html', {
        **_letterhead(patient),
        'visits_newest_first': visits_newest_first,
        'pages_data': pages_data,
        'active_page_number': active_page_number,
        'initial_boxes': initial_boxes,
        'visits_json': {key: {'visit_no': visit['visit_no']} for key, visit in visits_by_id.items()},
        'pages_json': pages_data,
        'save_url': reverse('case_files:save', args=[_hashid.encode_id(patient.id)]),
    })


@never_cache
@doctor_only_403
@require_POST
def case_file_save(request, hid):
    try:
        patient_id = _hashid.decode_hash(hid)
    except Exception:
        return JsonResponse({'success': False, 'error': 'Patient not found.'}, status=404)

    patient = get_object_or_404(Patient, pk=patient_id)

    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON payload.'}, status=400)

    raw_page_number = payload.get('page_number')
    raw_visit_ids = payload.get('visit_ids')
    if not isinstance(raw_visit_ids, list):
        return JsonResponse({'success': False, 'error': 'visit_ids must be a list.'}, status=400)

    try:
        visit_ids = list(dict.fromkeys(int(vid) for vid in raw_visit_ids))
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'Invalid visit IDs.'}, status=400)

    if visit_ids:
        valid_visits = list(
            _completed_visits_qs(patient).filter(id__in=visit_ids)
        )
        if len(valid_visits) != len(visit_ids):
            return JsonResponse({
                'success': False,
                'error': 'All visits must belong to this patient and be completed with a prescription.',
            }, status=400)

    with transaction.atomic():
        if raw_page_number in ('new', None, ''):
            if not visit_ids:
                pages = _page_data(patient)
                return JsonResponse({
                    'success': True, 'deleted': True,
                    'active_page_number': pages[0]['page_number'] if pages else 1,
                    'pages': pages,
                })
            max_num = CaseFilePage.objects.filter(patient=patient).aggregate(m=Max('page_number'))['m'] or 0
            target_page_number = max_num + 1
        else:
            try:
                target_page_number = int(raw_page_number)
            except (TypeError, ValueError):
                return JsonResponse({'success': False, 'error': 'Invalid page number.'}, status=400)
            if target_page_number < 1:
                return JsonResponse({'success': False, 'error': 'Page number must be >= 1.'}, status=400)

        if visit_ids:
            conflict = CaseFileEntry.objects.filter(visit_id__in=visit_ids).exclude(
                page__patient=patient,
                page__page_number=target_page_number,
            ).select_related('page').first()
            if conflict:
                return JsonResponse({
                    'success': False,
                    'error': f'Visit is already on Page {conflict.page.page_number}.',
                }, status=400)

        existing_page = CaseFilePage.objects.filter(patient=patient, page_number=target_page_number).first()
        if not visit_ids:
            if existing_page:
                existing_page.delete()
            deleted = True
            active_page_number = None
        else:
            deleted = False
            if existing_page is None:
                existing_page = CaseFilePage.objects.create(
                    patient=patient,
                    page_number=target_page_number,
                    created_by=request.user,
                )
            existing_visit_ids = set(existing_page.entries.values_list('visit_id', flat=True))
            existing_page.entries.exclude(visit_id__in=visit_ids).delete()
            for vid in visit_ids:
                if vid not in existing_visit_ids:
                    CaseFileEntry.objects.create(page=existing_page, visit_id=vid)
            if existing_visit_ids != set(visit_ids):
                existing_page.save(update_fields=['updated_at'])
            active_page_number = existing_page.page_number

        pages = _page_data(patient)
        if active_page_number is None:
            active_page_number = pages[0]['page_number'] if pages else 1

    return JsonResponse({
        'success': True,
        'deleted': deleted,
        'active_page_number': active_page_number,
        'pages': pages,
    })
