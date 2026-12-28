import logging
from time import perf_counter
import json
import re
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django import forms
from clinic.print_preferences import paper_defaults
from django.shortcuts import render, redirect, get_object_or_404
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.template.loader import render_to_string
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required
from django.utils.decorators import method_decorator
from django.utils import timezone
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.core.paginator import Paginator
from django.utils.dateparse import parse_date

from notifications.emails import appointment_email
from medicine.models import *
from medicine import doses as dose_utils
from .models import *
from therapy.models import (
    BILLING_TYPE_CHOICES,
    BILLING_TYPE_PER_SESSION,
    PrescriptionTherapy,
    Therapy,
)
from doctor.decorators import role_required
from accounts.services.case_numbers import validate_case_number
from accounts.models import Patient, FamilyMember
from doctor.models import InnerMember
from doctor.utils import get_default_doctor
from billing.views import generate_bill_from_visit
from clinic.models import ClinicSettings
from .file_validation import validate_uploaded_document
from therapy import scheduling
from therapy.materials import parse_materials, sync_materials
from . import continuations
from .mixes import save_mix, dispense_item, move_mix, MIX_UNITS, PrescriptionMix

logger = logging.getLogger(__name__)


class _PrescriptionItemEditError(Exception):
    pass


class _BillGenerationFailure(Exception):
    pass


def parse_prescription_therapies(post_data, prescription=None):
    field_names = (
        'therapy_id[]',
        'therapy_item_id[]',
        'therapy_sessions[]',
        'therapy_frequency[]',
        'therapy_start[]',
        'therapy_notes[]',
        'therapy_billing_type[]',
        'therapy_session_price[]',
        'therapy_package_price[]',
    )
    values = [post_data.getlist(field_name) for field_name in field_names]
    if len({len(field_values) for field_values in values}) != 1:
        return None, 'Therapy details are incomplete. Please review the therapy list.'

    (
        therapy_ids,
        item_ids,
        sessions_list,
        frequencies,
        start_dates,
        notes_list,
        billing_types,
        session_prices,
        package_prices,
    ) = values
    schedules = post_data.getlist('therapy_schedule[]')
    if schedules and len(schedules) != len(therapy_ids):
        return None, 'Incomplete therapy schedules.'
    materials = post_data.getlist('therapy_materials[]')
    if materials and len(materials) != len(therapy_ids):
        return None, 'Incomplete therapy material rows.'
    existing_ids = set(
        prescription.therapies.values_list('id', flat=True)
    ) if prescription else set()
    parsed_rows = []
    submitted_item_ids = set()
    valid_frequencies = dict(PrescriptionTherapy.FREQUENCY_CHOICES)
    valid_billing_types = dict(BILLING_TYPE_CHOICES)

    for index, therapy_id in enumerate(therapy_ids):
        if not therapy_id:
            continue
        try:
            therapy = Therapy.objects.get(pk=int(therapy_id))
        except (Therapy.DoesNotExist, TypeError, ValueError):
            return None, 'Select a valid therapy.'

        item_id = item_ids[index].strip()
        if item_id:
            try:
                item_id = int(item_id)
            except ValueError:
                return None, 'Invalid prescribed therapy row.'
            if item_id not in existing_ids or item_id in submitted_item_ids:
                return None, 'Invalid prescribed therapy row.'
            submitted_item_ids.add(item_id)

        try:
            sessions = int(sessions_list[index])
        except (TypeError, ValueError):
            return None, 'Therapy sessions must be between 1 and 60.'
        if not 1 <= sessions <= 60:
            return None, 'Therapy sessions must be between 1 and 60.'

        billing_type = billing_types[index]
        if billing_type not in valid_billing_types:
            return None, 'Select a valid therapy billing type.'
        try:
            session_price = Decimal(session_prices[index])
            package_price = Decimal(package_prices[index]) if package_prices[index].strip() else None
        except (InvalidOperation, ValueError, TypeError):
            return None, 'Enter valid therapy prices.'
        if session_price < 0 or (package_price is not None and package_price < 0):
            return None, 'Therapy prices cannot be negative.'

        frequency = frequencies[index]
        if frequency not in valid_frequencies:
            return None, 'Select a valid therapy frequency.'

        start_value = start_dates[index].strip()
        start_date = parse_date(start_value) if start_value else None
        if start_value and start_date is None:
            return None, 'Enter a valid therapy start date.'

        if item_id and sessions < PrescriptionTherapy.objects.get(pk=item_id).sessions_done:
            return None, 'Total sessions cannot be less than completed sessions.'

        try:
            plan = None
            if schedules and schedules[index]:
                plan = scheduling.parse_plan(json.loads(schedules[index]), start_date, sessions,
                                             frequency, therapy.duration_minutes)
            material_rows = parse_materials(materials[index]) if materials else None
        except ValueError as exc:
            return None, str(exc)
        parsed_rows.append({
            'materials': material_rows,
            'plan': plan,
            'id': item_id or None,
            'therapy': therapy,
            'sessions': sessions,
            'frequency': frequency,
            'start_date': start_date,
            'notes': notes_list[index].strip(),
            'billing_type': billing_type,
            'total_sessions': sessions,
            'session_price': session_price,
            'package_price': package_price,
        })
    return parsed_rows, None


@transaction.atomic
def save_prescription_therapies(prescription, therapy_rows, *, dispense=None):
    if dispense is None:
        dispense = prescription.visit.visted_status == 'completed'
    existing_rows = {
        row.pk: row for row in prescription.therapies.select_for_update()
    }
    plans = [(r['id'], r['therapy'].name, r['plan']) for r in therapy_rows if r.get('plan')]
    if plans:
        checks = scheduling.check_plans(prescription.visit, existing_rows, plans, saving=True)
        for warnings in checks:
            if warnings:
                raise ValueError(warnings[0] + ' Review the schedule and select Book anyway to confirm.')
    submitted_ids = set()
    for row_data in therapy_rows:
        item = existing_rows.get(row_data['id']) if row_data['id'] else None
        if item is None:
            item = PrescriptionTherapy(prescription=prescription)
        item.therapy = row_data['therapy']
        item.sessions = row_data['sessions']
        item.frequency = row_data['frequency']
        plan = row_data.get('plan')
        if plan:
            item.start_time, item.duration_minutes = plan['start'], plan['duration']
        elif item.start_time:
            raise ValueError('Review the schedule for this therapy.')
        item.start_date = row_data['start_date']
        item.notes = row_data['notes']
        item.billing_type = row_data['billing_type']
        item.total_sessions = row_data['total_sessions']
        item.sessions = row_data['total_sessions']
        item.session_price = row_data['session_price']
        item.package_price = row_data['package_price']
        item.save()
        if plan:
            scheduling.save_plan(item, plan)
        sync_materials(item, row_data.get('materials'), dispense)
        submitted_ids.add(item.pk)

    for item in prescription.therapies.exclude(pk__in=submitted_ids):
        item.session_records.filter(status='scheduled').delete()
        sync_materials(item, {}, False)
        if item.session_records.exists() or item.therapy_bill_items.exists():
            if item.status != 'cancelled':
                item.status = 'cancelled'
                item.save(update_fields=['status', 'updated_at'])
        else:
            item.delete()


def normalize_advice_lines(value):
    value = (value or '').strip()
    if value.casefold() == 'none':
        return ''
    result = []
    seen = set()
    for line in value.splitlines():
        line = line.strip()
        if not line or line.casefold() == 'none':
            continue
        line = line[:100]
        key = line.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(line)
        if len(result) == 50:
            break
    return '\n'.join(result)


def resolve_hid(hid):
    """Resolve a path id that is a hashid.
    Returns integer id or None.
    Logs a warning when decoding fails instead of failing silently.
    """
    if not hid:
        return None
    try:
        from doctor import hashid as _hashid
        return _hashid.decode_hash(str(hid))
    except Exception as exc:
        logger.warning("Hashid decode failed for value %r: %s", hid, exc)

    # Numeric ID fallback (e.g. during development or admin access)
    if isinstance(hid, str) and hid.isdigit():
        try:
            return int(hid)
        except Exception:
            pass

    logger.warning("resolve_hid: could not resolve %r to a valid integer id", hid)
    return None



@role_required(('doctor', 'biller'))
def search_patients(request):
    """Search for patients (main user or family member)."""
    query = request.GET.get('q', '').strip()

    if not query or len(query) < 2:
        return JsonResponse({'results': []})

    try:
        results = []

        # Search main patients
        patients = Patient.objects.filter(
            Q(user__first_name__icontains=query) |
            Q(user__last_name__icontains=query) |
            Q(user__email__icontains=query) |
            Q(phone__icontains=query) |
            Q(case_no__icontains=query)
        ).select_related('user').values(
            'id', 'user__first_name', 'user__last_name', 'phone', 'user__email', 'case_no'
        )[:10]

        for p in patients:
            full_name = f"{p['user__first_name']} {p['user__last_name']}".strip() or p['user__email']
            case_no = p.get('case_no') or ''
            case_suffix = f' · Case #{case_no}' if case_no else ''
            results.append({
                'id': f"patient_{p['id']}",
                'name': full_name + case_suffix,
                'type': 'Main Patient',
                'phone': p['phone'] or 'N/A',
                'display': f"{full_name}{case_suffix} (Main Patient) - {p['phone'] or 'No Phone'}"
            })

        # Search family members
        family_members = FamilyMember.objects.filter(
            Q(name__icontains=query) |
            Q(phone__icontains=query) |
            Q(case_no__icontains=query)
        ).select_related('patient__user').values(
            'id', 'name', 'relation', 'phone', 'case_no'
        )[:10]

        for fm in family_members:
            case_no = fm.get('case_no') or ''
            case_suffix = f' · Case #{case_no}' if case_no else ''
            results.append({
                'id': f"family_{fm['id']}",
                'name': fm['name'] + case_suffix,
                'type': f"Family Member ({fm['relation']})",
                'phone': fm['phone'] or 'N/A',
                'display': f"{fm['name']}{case_suffix} ({fm['relation']}) - {fm['phone'] or 'No Phone'}"
            })

        logger.debug("search_patients: query=%r returned %d results", query, len(results))
        return JsonResponse({'results': results})

    except Exception as exc:
        logger.exception("search_patients: unexpected error for query %r: %s", query, exc)
        return JsonResponse({'error': 'Search error. Please try again.'}, status=500)


def generate_slots(selected_date=None, *, clinic=None):
    clinic = clinic or ClinicSettings.get()
    start_time    = clinic.start_time
    end_time      = clinic.end_time
    lunch_start   = clinic.lunch_start
    lunch_end     = clinic.lunch_end
    interval      = clinic.slot_duration

    slots = []
    current = datetime.combine(datetime.today(), start_time)
    end_dt  = datetime.combine(datetime.today(), end_time)

    while current < end_dt:
        current_time = current.time()
        if lunch_start and lunch_end:
            if lunch_start <= current_time < lunch_end:
                current += timedelta(minutes=interval)
                continue
        slots.append(current_time)
        current += timedelta(minutes=interval)

    return slots


def _booking_days(start, count, doctor, clinic, slots):
    """Use the same availability rules for the strip, slot API and final POST."""
    from doctor.models import DoctorLeave

    now = timezone.localtime()
    dates = (start, start + timedelta(days=count - 1))
    leaves = {leave.date: leave for leave in DoctorLeave.objects.filter(
        doctor=doctor, date__range=dates
    )}
    booked = set(Appointment.booked_slots().filter(
        appointment_date__range=dates, doctor=doctor, is_archived=False,
    ).values_list('appointment_date', 'time_slot'))
    weekdays = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
    for offset in range(count):
        day = start + timedelta(days=offset)
        reason = ''
        available = []
        leave = leaves.get(day)
        if not clinic.is_working_day(weekdays[day.weekday()]):
            reason = 'Clinic closed'
        elif leave and leave.leave_type == 'full_day':
            reason = 'Doctor on leave'
        else:
            available = [
                slot for slot in slots
                if not (day == now.date() and slot <= now.time())
                and (day, slot) not in booked
                and not (leave and leave.covers_time_slot(slot, clinic=clinic))
            ]
            if not available:
                reason = 'No slots left today' if day == now.date() else 'Fully booked'
        yield {'date': day, 'reason': reason, 'slots': available}


def get_available_slots(selected_date, doctor, *, clinic=None):
    today = timezone.localdate()
    if selected_date < today or selected_date > today + timedelta(days=30):
        return []
    clinic = clinic or ClinicSettings.get()
    return next(_booking_days(selected_date, 1, doctor, clinic, generate_slots(clinic=clinic)))['slots']


def get_slots(request):
    date_str = request.GET.get('appointment_date')

    if not date_str:
        return JsonResponse({'error': 'Date is required'})

    try:
        selected_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return JsonResponse({'error': 'Invalid date format'})

    clinic = ClinicSettings.get()
    today = timezone.localdate()

    if selected_date < today:
        return JsonResponse({
            'slots': [],
            'message': 'Past date booking is not allowed'
        })

    max_booking_date = today + timedelta(days=30)
    if selected_date > max_booking_date:
        return JsonResponse({
            'slots': [],
            'message': 'Booking allowed only for next 30 days'
        })

    day_map = {
        0: 'mon', 1: 'tue', 2: 'wed', 3: 'thu',
        4: 'fri', 5: 'sat', 6: 'sun',
    }

    selected_day = day_map[selected_date.weekday()]

    if not clinic.is_working_day(selected_day):
        return JsonResponse({
            'slots': [],
            'message': 'Clinic is closed on this day'
        })

    doctor = get_default_doctor()
    filtered_slots = [slot.strftime("%I:%M %p") for slot in get_available_slots(selected_date, doctor, clinic=clinic)]
    return JsonResponse({'slots': filtered_slots})

@login_required
@require_POST
@transaction.atomic
def cancel_appointment(request, hid):
    member = InnerMember.objects.filter(user=request.user, role__in=('doctor', 'biller')).first()
    appointments = Appointment.objects.select_for_update().filter(is_archived=False)
    if member and member.role == 'doctor':
        appointments = appointments.filter(Q(doctor=member) | Q(doctor__isnull=True))
    appointment = get_object_or_404(appointments, pk=resolve_hid(hid))
    if not member and appointment.patient.user_id != request.user.pk:
        return JsonResponse({'success': False, 'error': 'Not your appointment.'}, status=403)

    try:
        payload = json.loads(request.body or '{}') if request.content_type == 'application/json' else request.POST
    except ValueError:
        return JsonResponse({'success': False, 'error': 'Invalid request.'}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({'success': False, 'error': 'Invalid request.'}, status=400)

    reason = payload.get('cancellation_reason')
    if reason is None:
        reason = ''
    if not isinstance(reason, str):
        return JsonResponse({'success': False, 'error': 'Invalid reason.'}, status=400)
    reason = reason.strip()
    if reason == 'Other' and not member:
        detail = payload.get('other_reason', '')
        if not isinstance(detail, str):
            return JsonResponse({'success': False, 'error': 'Invalid reason.'}, status=400)
        reason = detail.strip() or 'Other'

    if member and not reason:
        return JsonResponse({'success': False, 'error': 'Cancellation reason is required.'}, status=400)
    if appointment.status not in ('pending', 'confirmed'):
        return JsonResponse({'success': False, 'error': 'This appointment cannot be cancelled.'}, status=400)
    if not member and appointment.patient_cancel_action != 'cancel':
        phone = ClinicSettings.get().phone
        error = 'Online cancellation is closed. Please call the clinic' + (f': {phone}' if phone else '.')
        return JsonResponse({'success': False, 'error': error}, status=400)

    appointment.status = 'cancelled'
    appointment.cancellation_reason = reason
    appointment.save(update_fields=['status', 'cancellation_reason'],
                     request_outcome='Cancelled by Clinic' if member else 'Cancelled by Patient')
    appointment_email(appointment, 'appointment_cancelled' if member else 'patient_cancelled_alert')
    return JsonResponse({
        'success': True,
        'status': appointment.get_status_display(),
        'status_raw': appointment.status,
        'appointment_date': appointment.appointment_date.isoformat(),
        'time_slot': appointment.time_slot.strftime('%I:%M %p'),
    })


# Delete Appointment (Doctor Side)
@login_required
@role_required('doctor')
def delete_appointment(request, hid):
    if InnerMember.objects.filter(user=request.user, role='biller').exists():
        return HttpResponseForbidden()
    if request.method == 'POST':
        appointment_id_val = resolve_hid(hid)
        appointment = get_object_or_404(Appointment, id=appointment_id_val, is_archived=False)
        appointment.delete()
        messages.success(request, 'Appointment deleted successfully.')
    return redirect('appointment:manage_appointments')


def _doctor_only_forbidden(request):
    if not request.user.is_authenticated:
        return None
    if InnerMember.objects.filter(user=request.user, role='biller').exists():
        return HttpResponseForbidden()
    return None


@method_decorator([never_cache, role_required(("doctor", "biller"))], name="dispatch")
class Manage_appointments(View):
    def get(self, request):
        is_biller = request.user.innermember.role == 'biller'

        search           = request.GET.get('search', '')
        appointment_date = request.GET.get('appointment_date', '')
        status           = 'all' if 'open' in request.GET else request.GET.get('status', 'all')
        patient_hid = request.GET.get('patient', '').strip()
        family_member_hid = request.GET.get('family_member', '').strip()
        filter_patient = None
        filter_family_member = None

        appointments = Appointment.visible_to_staff(request.user.innermember)

        if patient_hid:
            from doctor import hashid as _hashid
            try:
                filter_patient = get_object_or_404(Patient, id=_hashid.decode_hash(patient_hid))
            except Exception:
                raise Http404('Patient not found')
            appointments = appointments.filter(patient=filter_patient)
            if family_member_hid:
                try:
                    filter_family_member = get_object_or_404(
                        FamilyMember,
                        id=_hashid.decode_hash(family_member_hid),
                        patient=filter_patient,
                    )
                except Exception:
                    raise Http404('Family member not found')
                appointments = appointments.filter(family_member=filter_family_member)
            else:
                appointments = appointments.filter(family_member__isnull=True)

        if search:
            appointments = appointments.filter(
                Q(patient__user__first_name__icontains=search) |
                Q(patient__user__last_name__icontains=search) |
                Q(patient__phone__icontains=search) |
                Q(family_member__name__icontains=search) |
                Q(family_member__phone__icontains=search)
            )

        if appointment_date:
            appointments = appointments.filter(appointment_date=appointment_date)

        appointment_status_counts = {
            row['status']: row['total']
            for row in appointments.values('status').annotate(total=Count('pk'))
        }
        appointment_status_counts['all'] = sum(appointment_status_counts.values())
        to_see_filter = Q(status='confirmed') & (Q(visit__isnull=True) | ~Q(visit__visted_status='completed'))
        to_see_appointments = appointments.filter(
            appointment_date__gte=timezone.localdate(),
        ).filter(to_see_filter).distinct()
        to_see_count = to_see_appointments.count()

        if status == 'to_see':
            appointments = to_see_appointments
        elif status and status != 'all':
            appointments = appointments.filter(status=status)

        appointments = appointments.prefetch_related('visit_set', 'emails').order_by('-appointment_date', '-time_slot')

        paginator = Paginator(appointments, 10)
        page_obj  = paginator.get_page(request.GET.get('page'))

        context = {
            'appointments'    : page_obj,
            'page_obj'        : page_obj,
            'search'          : search,
            'appointment_date': appointment_date,
            'status'          : status,
            'appointment_status_counts': appointment_status_counts,
            'to_see_count': to_see_count,
            'today': timezone.localdate(),
            'filter_patient'  : filter_family_member or filter_patient,
            'filter_patient_name': (
                filter_family_member.name if filter_family_member
                else (filter_patient.user.get_full_name() or filter_patient.user.username) if filter_patient
                else ''
            ),
            'patient_hid'     : patient_hid,
            'family_member_hid': family_member_hid,
            'is_biller': is_biller,
        }

        return render(request, 'doctor/manage_appointments.html', context)


@role_required(('doctor', 'biller'))
def appointment_detail_modal(request, hid):
    appointment_id = resolve_hid(hid) if len(hid) <= 11 else None
    if not appointment_id or appointment_id >= 2**63:
        raise Http404
    appointment = get_object_or_404(
        Appointment.visible_to_staff(request.user.innermember).select_related('patient__user', 'family_member', 'doctor__user', 'booked_by')
        .prefetch_related('visit_set', 'emails'), id=appointment_id, is_archived=False,
    )
    visit = appointment.rx_visit
    prescription = None
    prescription_items = []
    prescription_therapies = []

    if visit and request.user.innermember.role == 'doctor':
        prescription = Prescription.objects.filter(visit=visit).first()
        if prescription:
            prescription_items = prescription.items.select_related(
                'medicine_variant', 'medicine_variant__medicine'
            ).all()
            prescription_therapies = prescription.therapies.exclude(status='cancelled').select_related('therapy').prefetch_related('session_records', 'materials__medicine__medicine').all()

    person = appointment.family_member or appointment.patient
    account = appointment.patient.user
    name = person.name if appointment.family_member else account.get_full_name() or account.username
    words = name.split()
    initials = name[:1] + (words[-1][0] if len(words) > 1 else '')
    age = None
    if person.dob:
        today = timezone.localdate()
        age = today.year - person.dob.year - ((today.month, today.day) < (person.dob.month, person.dob.day))

    booker = appointment.booked_by or account
    booked_by = booker.get_full_name() or booker.username
    doctor = appointment.doctor or (visit and visit.doctor)
    doctor_name = f"Dr. {doctor.user.get_full_name() or doctor.user.username}" if doctor else ''
    label = appointment.staff_status
    pill, icon = {
        'Pending': ('badge-pending', 'clock'),
        'Confirmed': ('status-confirmed', 'check'),
        'In Visit': ('status-in-visit', 'pencil'),
        'Completed': ('status-completed', 'check-circle'),
        'Cancelled': ('status-cancelled', 'x-circle'),
        'Rejected': ('status-cancelled', 'x-circle'),
        'Missed': ('status-cancelled', 'x-circle'),
    }[label]

    events = {event.kind: event.created_at for event in appointment.emails.all()}
    booked_on = appointment.created_at or events.get('booking_requested')
    timeline = [dict(title='Requested', who=booked_by, at=booked_on, reached=True)]
    if appointment.status == 'cancelled':
        _, actor, cancelled_at = appointment.cancellation_event
        timeline.append(dict(title=label, who=actor, at=cancelled_at,
                             reached=True, reason=appointment.cancellation_reason, cancelled=True))
    elif label == 'Missed':
        timeline.append(dict(title=label, reached=True))
    else:
        completed = label == 'Completed'
        billed_at = None
        if completed and visit:
            billed_at = visit.bills.filter(is_addon=False).order_by('created_at').values_list('created_at', flat=True).first()
        timeline.extend([
            dict(title='Confirmed', who='Clinic', at=events.get('appointment_confirmed'), reached=label != 'Pending'),
            dict(title='In Visit', who=doctor_name, at=visit and visit.created_at, reached=completed or label == 'In Visit'),
            dict(title='Completed', who=doctor_name, at=billed_at, approximate=True, reached=completed),
        ])

    member = request.user.innermember
    dialog = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    template = 'doctor/appointment_detail_modal.html' if dialog else 'doctor/appointment_detail.html'
    return render(request, template, {
        'status_pill': pill,
        'status_icon': icon,
        'status_label': label,
        'person': person, 'patient_name': name, 'initials': initials.upper(),
        'age': age, 'booked_by': booked_by, 'booked_on': booked_on, 'doctor_name': doctor_name,
        'timeline': timeline, 'dialog': dialog,
        'is_doctor': member.role == 'doctor' and appointment.doctor_id in (None, member.pk),
        'can_cancel': member.role == 'biller' or appointment.doctor_id in (None, member.pk),
        'appointment'       : appointment,
        'visit'             : visit if member.role == 'doctor' else None,
        'prescription'      : prescription,
        'prescription_therapies': prescription_therapies,
        'prescription_items': prescription_items,
    })


@login_required
@role_required(('doctor', 'biller'))
@require_POST
@transaction.atomic
def confirm_appointment(request, hid):
    appointment = get_object_or_404(
        Appointment.visible_to_staff(request.user.innermember).select_for_update(), pk=resolve_hid(hid),
    )
    if appointment.status != 'pending':
        if request.headers.get('x-requested-with') != 'XMLHttpRequest':
            messages.error(request, 'Only pending appointments can be confirmed.')
            return redirect('appointment:manage_appointments')
        return JsonResponse({'success': False, 'error': 'Only pending appointments can be confirmed.'}, status=400)
    appointment.status = 'confirmed'
    appointment.save(update_fields=['status'])
    appointment_email(appointment, 'appointment_confirmed')
    if request.headers.get('x-requested-with') != 'XMLHttpRequest':
        messages.success(request, 'Appointment confirmed.')
        return redirect('appointment:manage_appointments')
    return JsonResponse({'success': True, 'status': appointment.status})


@login_required
@role_required(('doctor', 'biller'))
@require_POST
@transaction.atomic
def reject_appointment(request, hid):
    appointment = get_object_or_404(
        Appointment.visible_to_staff(request.user.innermember).select_for_update(), pk=resolve_hid(hid),
    )
    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        payload = {}
    reason = (payload.get('cancellation_reason') or request.POST.get('cancellation_reason') or '').strip()
    if not reason:
        if request.headers.get('x-requested-with') != 'XMLHttpRequest':
            messages.error(request, 'Cancellation reason is required (at least 5 characters).')
            return redirect('appointment:manage_appointments')
        return JsonResponse({'success': False, 'error': 'Cancellation reason is required.'}, status=400)
    if len(reason) < 5:
        if request.headers.get('x-requested-with') != 'XMLHttpRequest':
            messages.error(request, 'Cancellation reason must be at least 5 characters.')
            return redirect('appointment:manage_appointments')
        return JsonResponse({'success': False, 'error': 'Cancellation reason must be at least 5 characters.'}, status=400)
    if appointment.status != 'pending':
        if request.headers.get('x-requested-with') != 'XMLHttpRequest':
            messages.error(request, 'Only pending appointments can be rejected.')
            return redirect('appointment:manage_appointments')
        return JsonResponse({'success': False, 'error': 'Only pending appointments can be rejected.'}, status=400)
    appointment.status = 'cancelled'
    appointment.cancellation_reason = reason
    appointment.save(update_fields=['status', 'cancellation_reason'],
                     request_outcome='Rejected by Clinic')
    appointment_email(appointment, 'appointment_rejected')
    if request.headers.get('x-requested-with') != 'XMLHttpRequest':
        messages.success(request, 'Appointment rejected.')
        return redirect('appointment:manage_appointments')
    return JsonResponse({'success': True, 'status': appointment.status})


@method_decorator([never_cache, role_required(("doctor", "biller"))], name="dispatch")
class Add_appointment(View):
    def get(self, request):
        return render(request, "doctor/add_appointment.html")

    def post(self, request):
        patient_selection = request.POST.get("patient_selection")
        appointment_date = request.POST.get("appointment_date")
        time_slot_raw    = request.POST.get("time_slot", "").strip()
        notes            = request.POST.get("notes")
        doctor           = get_default_doctor()

        # Parse patient_selection
        if not patient_selection or '_' not in patient_selection:
            messages.error(request, "Please select a valid patient")
            return redirect('appointment:add_appointment')
        selection_type, selection_id = patient_selection.split('_', 1)

        patient = None
        family_member = None

        if selection_type == 'patient':
            try:
                patient = Patient.objects.get(id=selection_id)
            except Patient.DoesNotExist:
                messages.error(request, "Patient not found")
                return redirect('appointment:add_appointment')

        elif selection_type == 'family':
            try:
                family_member = FamilyMember.objects.get(id=selection_id)
                patient = family_member.patient
            except FamilyMember.DoesNotExist:
                messages.error(request, "Family member not found")
                return redirect('appointment:add_appointment')
        else:
            messages.error(request, "Invalid selection")
            return redirect('appointment:add_appointment')

        # Convert time to 24h format
        try:
            if "AM" in time_slot_raw.upper() or "PM" in time_slot_raw.upper():
                time_slot = datetime.strptime(time_slot_raw, "%I:%M %p").time()
            else:
                time_slot = datetime.strptime(time_slot_raw, "%H:%M").time()
        except ValueError:
            messages.error(request, "Invalid time format")
            return redirect('appointment:add_appointment')

        try:
            appointment_date_obj = datetime.strptime(appointment_date, "%Y-%m-%d").date()
        except ValueError:
            messages.error(request, "Invalid appointment date")
            return redirect('appointment:add_appointment')

        today = timezone.localdate()
        if appointment_date_obj < today:
            messages.error(request, "Past date booking is not allowed")
            return redirect('appointment:add_appointment')

        if appointment_date_obj > today + timedelta(days=30):
            messages.error(request, "Booking allowed only for next 30 days")
            return redirect('appointment:add_appointment')

        clinic = ClinicSettings.get()
        day_map = {
            0: 'mon', 1: 'tue', 2: 'wed', 3: 'thu',
            4: 'fri', 5: 'sat', 6: 'sun',
        }
        if not clinic.is_working_day(day_map[appointment_date_obj.weekday()]):
            messages.error(request, "Clinic is closed on this day")
            return redirect('appointment:add_appointment')

        if appointment_date_obj == today and time_slot <= timezone.localtime().time():
            messages.error(request, "Past time slot booking is not allowed")
            return redirect('appointment:add_appointment')

        if Appointment.booked_slots().filter(
            is_archived=False,
            doctor=doctor,
            appointment_date=appointment_date_obj,
            time_slot=time_slot
        ).exists():
            messages.error(request, "This slot is already booked")
            return redirect('appointment:add_appointment')

        # Doctor Leave Check
        from doctor.models import DoctorLeave
        leave = DoctorLeave.objects.filter(doctor=doctor, date=appointment_date_obj).first()
        if leave and leave.covers_time_slot(time_slot):
            messages.error(request, leave.get_error_message())
            return redirect('appointment:add_appointment')

        # Create appointment
        try:
            appointment = Appointment.objects.create(
                patient          = patient,
                family_member    = family_member,
                doctor           = doctor,
                appointment_date = appointment_date_obj,
                time_slot        = time_slot,
                notes            = notes,
                booked_by        = request.user,
            )
            appointment_email(appointment, "booking_requested")
        except IntegrityError:
            messages.error(request, "This slot is already booked")
            return redirect('appointment:add_appointment')

       
        return redirect('appointment:manage_appointments')



@method_decorator(login_required(login_url='login'), name='dispatch')
class Book_appointment(View):

    def get(self, request):

        clinic = ClinicSettings.get()
        receipt_id = request.session.pop('booking_receipt', None)
        receipt = None
        if receipt_id:
            receipt = Appointment.objects.select_related('family_member', 'doctor__user').filter(
                pk=receipt_id, patient__user=request.user, booked_by=request.user
            ).first()
        doctor = receipt.doctor if receipt else get_default_doctor()
        today = timezone.localdate()
        slots = generate_slots(clinic=clinic)
        days = [] if receipt else list(_booking_days(today, 14, doctor, clinic, slots))
        return render(request, "appointment.html", {
            'receipt': receipt,
            'doctor': doctor,
            'family_members': FamilyMember.objects.filter(patient__user=request.user),
            'member_dob_max': (today - timedelta(days=1)).isoformat(),
            'booking_days': days,
            'no_dates': not any(day['slots'] for day in days),
            'slot_labels': [slot.strftime('%I:%M %p') for slot in slots],
        })

    def post(self, request):
        started = perf_counter()
        try:
            return self._book(request, started)
        finally:
            logger.info("booking view_ms=%.2f", (perf_counter() - started) * 1000)

    def _book(self, request, started):

        name             = request.POST.get('name', '').strip()
        appointment_date = parse_date(request.POST.get("date", ""))
        if appointment_date is None:
            messages.error(request, "Invalid appointment date")
            return redirect('appointment:appointment')
        time_slot        = request.POST.get("time_slot", "").strip()
        notes            = request.POST.get("message")
        family_member_id = request.POST.get("family_member_id")


        try:

            # 12-hour format
            if "AM" in time_slot.upper() or "PM" in time_slot.upper():

                parsed_time = datetime.strptime(
                    time_slot,
                    "%I:%M %p"
                )

            else:

                # 24-hour format
                parsed_time = datetime.strptime(
                    time_slot,
                    "%H:%M"
                )

            time_24 = parsed_time.time()

        except ValueError:

            messages.error(
                request,
                "Invalid time format"
            )

            return redirect('appointment:appointment')

        try:
            patient = request.user.patient
        except Patient.DoesNotExist:
            messages.error(request, "Patient profile not found. Please contact support.")
            return redirect('appointment:appointment')

        # Doctor fetch
        doctor = get_default_doctor()

        checking = perf_counter()
        slots = get_available_slots(appointment_date, doctor)
        checked = perf_counter()
        if time_24 not in slots:
            messages.error(request, "Selected slot is not available")
            return redirect('appointment:appointment')

        # Family member resolve
        family_member = None

        if family_member_id:

            try:

                family_member = FamilyMember.objects.get(
                    id=family_member_id,
                    patient=patient
                )

            except FamilyMember.DoesNotExist:

                family_member = None


        try:
            saving = perf_counter()
            logger.info("booking validation_ms=%.2f slot_ms=%.2f",
                        (checking - started + saving - checked) * 1000, (checked - checking) * 1000)
            appointment = Appointment.objects.create(

                patient=patient,
                family_member=family_member,
                doctor=doctor,

                # WHO BOOKED
                booked_by=request.user,

                appointment_date=appointment_date,

                # IMPORTANT
                time_slot=time_24,

                notes=notes,
            )
            notifying = perf_counter()
            appointment_email(appointment, "booking_requested")
            logger.info("booking save_ms=%.2f notifications_ms=%.2f",
                        (notifying - saving) * 1000, (perf_counter() - notifying) * 1000)
        except IntegrityError:
            messages.error(request, "This slot is already booked")
            return redirect('appointment:appointment')

        request.session['booking_receipt'] = appointment.pk
        return redirect('appointment:appointment')


@method_decorator([never_cache, role_required("doctor")], name="dispatch")
class StartVisitView(View):
    def get(self, request, hid):
        if InnerMember.objects.filter(user=request.user, role='biller').exists():
            return HttpResponseForbidden()
        # Resolve incoming identifier which may be a numeric PK or a hashid.
        appointment_id = resolve_hid(hid)

        appointment = None
        if appointment_id is not None:
            # Prefer active (not archived) appointment
            appointment = Appointment.objects.filter(id=appointment_id, is_archived=False).first()
            # Fallback to any appointment with that id (in case data is inconsistent)
            if not appointment:
                appointment = Appointment.objects.filter(id=appointment_id).first()

        if not appointment:
            # The incoming value might be a Visit id (numeric or hashid).
            try:
                from doctor import hashid as _hashid
                if isinstance(hid, str) and hid.isdigit():
                    possible_vid = int(hid)
                else:
                    possible_vid = _hashid.decode_hash(hid)
            except Exception:
                possible_vid = None

            if possible_vid:
                visit_obj = Visit.objects.filter(id=possible_vid).select_related('appointment').first()
                if visit_obj and visit_obj.appointment:
                    # Redirect to prescription for this visit (use hashed id)
                    from doctor import hashid as _hashid
                    return redirect("appointment:prescription", hid=_hashid.encode_id(visit_obj.id))

        # If still no appointment found, raise 404
        appointment = get_object_or_404(Appointment, id=getattr(appointment, 'id', None), is_archived=False)

        visit, created = Visit.objects.get_or_create(
            appointment=appointment,
            defaults={
                "patient": appointment.patient,
                "doctor": appointment.doctor,
                "visted_status": 'in_progress',
            }
        )

        # redirect using encoded hid so URL shows short id
        from doctor import hashid as _hashid
        return redirect("appointment:prescription", hid=_hashid.encode_id(visit.id))


# ─────────────────────────────────────────
# Prescription (Doctor)
# ─────────────────────────────────────────

@method_decorator([never_cache, role_required("doctor")], name="dispatch")
class PrescriptionView(View):
    def parse_dosage(self, dosage):
        return parse_dosage(dosage)

    def get(self, request, hid, *, case_no_error=None):
        visit_id = resolve_hid(hid)
        visit = get_object_or_404(Visit, id=visit_id)
        # Canonicalize prescription URL to hashed visit id
        try:
            from doctor import hashid as _hashid
            canonical = _hashid.encode_id(visit.id)
            if hid != canonical:
                return redirect('appointment:prescription', hid=canonical)
        except Exception:
            pass
        
        today = timezone.now().date()
        is_today = visit.appointment.appointment_date == today

        appt = visit.appointment
        # Block overdue appointments without prescription from opening prescription page
        if appt.is_overdue:
            has_prescription = Prescription.objects.filter(visit=visit).exists()
            if not has_prescription:
                from django.contrib import messages
                messages.error(request, 'Overdue appointment: use Action to mark no-show / reschedule / late entry.')
                return redirect('appointment:manage_appointments')

        prescription = Prescription.objects.filter(visit=visit).first()
        variants = MedicineVariant.objects.filter(medicine__is_active=True)
        items = continuations.editor_items().filter(prescription=prescription) if prescription else []
        if request.GET.get('history') == 'medicines':
            if 'application/json' in request.headers.get('Accept', ''):
                return JsonResponse(continuations.history_payload(visit, items))
            return render(request, 'doctor/partials/previous_items.html', {
                'history': list(continuations.choices(visit, items)),
            })
        prescription_therapies = prescription.therapies.exclude(status='cancelled').select_related('therapy').prefetch_related('session_records', 'materials__medicine__medicine') if prescription else []
        therapy_options = Therapy.objects.filter(is_active=True)
        lab_documents = visit.lab_documents.all()
        patient_record = appt.family_member or appt.patient

        continuations.prepare_editor(items)

        return render(request, 'doctor/prescription.html', {
            'visit': visit,
            'patient_record': patient_record,
            'prescription': prescription,
            'case_no_error': case_no_error,
            'case_no': request.POST.get('case_no', patient_record.case_no),
            'variants': variants,
            'items': items,
            'has_earlier_items': continuations.earlier_items(visit).exists(),
            'mix_count': sum(hasattr(item, 'mix') for item in items),
            'material_catalog': [
                dict(id=v.pk, name=v.medicine.name, power=v.power, pack=v.pack_name, plural=v.pack_plural,
                     price=v.selling_price, size=v.pack_size or 1, available=v.stock_qty_base)
                for v in variants.select_related('medicine')
            ],
            'mix_units': MIX_UNITS,
            'mix_catalog': [dict(id=v.pk, name=v.medicine.name, power=v.power,
                                 size=v.pack_size, unit=v.pack_unit, price=v.selling_price,
                                 available=v.stock_qty_base)
                            for v in variants.filter(pack_unit__in=['g','ml'], pack_size__gt=0).select_related('medicine')],
            'dose_format': dose_utils.editor_dose_format(),
            'dose_configs': {
                item.medicine_variant_id: dose_utils.dose_config(item.medicine_variant)
                for item in items if item.medicine_variant_id
            },
            'prescription_therapies': prescription_therapies,
            'therapy_options': therapy_options,
            'lab_documents': lab_documents,
            'visit_completed': visit.visted_status == 'completed' or visit.appointment.status == 'completed',
            'is_today': is_today,
            'submitted_form_data': request.session.pop(
                f'prescription_form_data_{visit.pk}', {}
            ),
        })

    @transaction.atomic
    def reduce_stock(self, prescription):
        pending_items = prescription.items.select_for_update().filter(
            should_deduct=True, was_deducted=False
        ).order_by('medicine_variant_id', 'pk')
        for item in pending_items:
            try:
                dispense_item(item)
            except ValueError as exc:
                raise _PrescriptionItemEditError(str(exc)) from exc
            item.should_deduct, item.was_deducted = False, True
            item.save(update_fields=['should_deduct', 'was_deducted', 'updated_at'])

    def save_items(self, request, prescription, start=0):
        mixes = request.POST.getlist("mix[]")
        dose_units = request.POST.getlist("dose_unit")
        overrides = request.POST.getlist("quantity")
        variant_ids = request.POST.getlist("variant_id[]")
        item_ids = request.POST.getlist("item_id[]")
        morning_list = request.POST.getlist("morning")
        afternoon_list = request.POST.getlist("afternoon")
        evening_list = request.POST.getlist("evening")
        night_list = request.POST.getlist("night")
        meal_list = request.POST.getlist("meal")
        anupana_list = request.POST.getlist("anupana")
        days_list = request.POST.getlist("days")
        notes_list = request.POST.getlist("medicine_notes")
        deduct_list = request.POST.getlist("should_deduct[]")

        if any(len(values) != len(variant_ids) for values in (
            item_ids, morning_list, afternoon_list, evening_list, night_list,
            meal_list, days_list, notes_list, dose_units or variant_ids, overrides or variant_ids,
        )):
            raise _PrescriptionItemEditError('Incomplete medicine row. Please check the prescription.')
        submitted_item_ids = []

        for i, (item_id_str, v_id, m, a, e, n, meal, days, medicine_notes) in enumerate(zip(item_ids, variant_ids, morning_list, afternoon_list, evening_list, night_list, meal_list, days_list, notes_list)):
            position = start + i
            if v_id == 'mix':
                try:
                    mix = save_mix(
                        prescription, item_id_str, position, mixes[i], (m, a, e, n),
                        dose_units[i], days, meal, anupana_list[i], medicine_notes, str(i) in deduct_list,
                    )
                except (ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError,
                        PrescriptionMix.DoesNotExist) as exc:
                    raise _PrescriptionItemEditError(f'Check mix ingredients and dose. {exc}') from exc
                submitted_item_ids.append(mix.pk)
                continue
            if not v_id:
                continue
            try:
                variant = MedicineVariant.objects.select_related('medicine__medicine_type').get(id=v_id)
            except (MedicineVariant.DoesNotExist, ValueError) as exc:
                raise _PrescriptionItemEditError('Medicine variant is unavailable.') from exc
            anupana = anupana_list[i].strip() if i < len(anupana_list) else ''
            sevan_kaal = meal if meal in dict(PrescriptionItem.SEVAN_KAAL_CHOICES) else ''
            should_deduct = str(i) in deduct_list
            try:
                days_value = int(days)
            except ValueError as exc:
                raise _PrescriptionItemEditError(
                    f"Could not save {variant.medicine.name}: invalid prescription details."
                ) from exc

            if item_id_str:
                try:
                    item_id_int = int(item_id_str)
                    item = PrescriptionItem.objects.get(
                        id=item_id_int, mix__isnull=True,
                        prescription=prescription,
                    )
                except (PrescriptionItem.DoesNotExist, ValueError) as exc:
                    raise _PrescriptionItemEditError(
                        f"Could not update {variant.medicine.name}: prescription item not found or invalid."
                    ) from exc
                if item.position != position:
                    item.position = position
                    item.save(update_fields=['position'])
                if item.dose_locked:
                    # The saved pack count already belongs to a stock movement or a bill.
                    if not item.was_deducted and item.should_deduct != should_deduct:
                        item.should_deduct = should_deduct
                        item.save(update_fields=['should_deduct'])
                    submitted_item_ids.append(item.pk)
                    continue
            else:
                item = PrescriptionItem(prescription=prescription, position=position)
            unit = dose_units[i] if dose_units else item.dose_unit
            override = overrides[i] if overrides else None
            try:
                if days_value <= 0:
                    raise ValueError('Days must be positive.')
                slots = tuple(dose_utils.amount(raw or '0') for raw in (m, a, e, n))
                if item.dose_parts != slots or not item.pk or parse_dosage(item.dosage)[4] != meal:
                    item.dosage = '-'.join(map(dose_utils.number, slots)) + f' ({meal})'
                item.medicine_variant = variant
                item.days = days_value
                item.set_quantity(unit, override)
                if item.dose_unit != 'apply' and not any(slots):
                    raise ValueError('Enter at least one dose.')
            except ValueError as exc:
                raise _PrescriptionItemEditError(f'{variant.medicine.name}: {exc}') from exc
            item.sevan_kaal = sevan_kaal
            item.anupana = anupana[:100]
            item.notes = medicine_notes
            item.should_deduct = should_deduct
            item.save()
            submitted_item_ids.append(item.pk)

        return submitted_item_ids

    def remove_items(self, prescription, ids):
        if not ids:
            return
        items = prescription.items.filter(pk__in=ids)
        for mix in PrescriptionMix.objects.select_for_update().filter(
            prescription=prescription, pk__in=ids, was_deducted=True
        ):
            try:
                move_mix(mix, restore=True)
            except ValueError as exc:
                raise _PrescriptionItemEditError(str(exc)) from exc
        items.delete()

    @transaction.atomic
    def change_row(self, request, visit_id):
        # Serialize row changes with visit completion, without submitting the rest of the visit.
        visit = get_object_or_404(Visit.objects.select_for_update(), pk=visit_id)
        prescription, _ = Prescription.objects.get_or_create(visit=visit)
        action = request.POST['row_action']
        ids = request.POST.getlist('item_id[]')
        if action == 'continue':
            rows, warnings = continuations.continue_items(prescription, request.POST.getlist('source_id'))
            return JsonResponse({
                'html': render_to_string('doctor/partials/prescription_rows.html', {'items': rows}),
                'warnings': warnings,
                'configs': {item.medicine_variant_id: dose_utils.dose_config(item.medicine_variant)
                            for item in rows if item.medicine_variant_id},
            })
        if action == 'delete':
            self.remove_items(prescription, ids)
            return JsonResponse({'deleted': True})
        if len(ids) != 1:
            raise _PrescriptionItemEditError('Choose one prescription row.')
        item = prescription.items.filter(pk=ids[0]).first() if ids[0] else None
        if ids[0] and not item:
            raise _PrescriptionItemEditError('Row no longer exists. Refresh the prescription.')
        if action == 'toggle' and item and not item.was_deducted:
            item.should_deduct = 'should_deduct[]' in request.POST
            item.save(update_fields=['should_deduct'])
            return JsonResponse({'id': item.pk})
        if action != 'save' or (item and item.dose_locked):
            raise _PrescriptionItemEditError('This row is locked. Refresh the prescription.')
        last = prescription.items.order_by('-position').first()
        position = item.position if item else (last.position + 1 if last else 0)
        saved = self.save_items(request, prescription, position)
        if len(saved) != 1:
            raise _PrescriptionItemEditError('Incomplete prescription row.')
        saved_item = prescription.items.get(pk=saved[0])
        return JsonResponse({'id': saved_item.pk, 'sr_no': saved_item.sr_no,
                             'continued': bool(saved_item.continued_date)})

    def post(self, request, hid):
        visit_id = resolve_hid(hid)
        if 'check_schedule' in request.POST:
            visit = get_object_or_404(Visit, id=visit_id)
            try:
                return JsonResponse({'warnings': scheduling.preview(visit, request.POST['check_schedule'])})
            except ValueError as exc:
                return JsonResponse({'error': str(exc)}, status=400)
        if 'row_action' in request.POST:
            try:
                return self.change_row(request, visit_id)
            except (_PrescriptionItemEditError, ValueError) as exc:
                return JsonResponse({'error': str(exc)}, status=400)
        visit = get_object_or_404(Visit, id=visit_id)
        uploaded_documents = request.FILES.getlist("lab_documents")
        valid_uploaded_documents = []
        for document in uploaded_documents:
            try:
                original_name = validate_uploaded_document(document)
            except ValidationError as exc:
                messages.error(request, f"{document.name}: {'; '.join(exc.messages)}")
                return redirect('appointment:prescription', hid=hid)
            valid_uploaded_documents.append((document, original_name))

        existing_prescription = Prescription.objects.filter(visit=visit).first()
        therapy_rows, therapy_error = parse_prescription_therapies(
            request.POST,
            existing_prescription,
        )
        if therapy_error:
            messages.error(request, therapy_error)
            return redirect('appointment:prescription', hid=hid)

        def clean_visit_text(field):
            value = (request.POST.get(field) or "").strip()
            return "" if value.casefold() == "none" else value

        is_completing = "complete_visit" in request.POST

        def preserve_form_data():
            request.session[f'prescription_form_data_{visit.pk}'] = {
                field: request.POST.getlist(field)
                for field in request.POST.keys()
                if field not in {'csrfmiddlewaretoken', 'item_id[]'}
            }

        deferred_messages = []
        new_bill_generated = False

        try:
            with transaction.atomic():
                visit = Visit.objects.select_for_update().get(pk=visit_id)
                person = visit.appointment.family_member or visit.patient
                try:
                    case_no = validate_case_number(request.POST.get('case_no'), person, required=True)
                except ValidationError as exc:
                    preserve_form_data()
                    return self.get(request, hid, case_no_error=exc.message)
                if person.case_no != case_no:
                    person.case_no = case_no
                    person.save(update_fields=['case_no'])

                was_already_completed = (
                    visit.visted_status == "completed"
                    or visit.appointment.status == "completed"
                )
                visit.symptoms = clean_visit_text("symptoms")
                visit.diagnosis = clean_visit_text("diagnosis")
                visit.notes = clean_visit_text("notes")
                if is_completing:
                    visit.visted_status = "completed"
                elif visit.visted_status != "completed":
                    visit.visted_status = "in_progress"
                visit.save()

                prescription, _ = Prescription.objects.get_or_create(visit=visit)
                prescription.pathya = normalize_advice_lines(request.POST.get('pathya'))
                prescription.apathya = normalize_advice_lines(request.POST.get('apathya'))
                vihar = (request.POST.get('vihar') or '').strip()
                prescription.vihar = '' if vihar.casefold() == 'none' else vihar
                prescription.save(update_fields=['pathya', 'apathya', 'vihar', 'updated_at'])
                try:
                    save_prescription_therapies(prescription, therapy_rows, dispense=is_completing or was_already_completed)
                except ValueError as exc:
                    raise _PrescriptionItemEditError(str(exc)) from exc

                existing_item_ids = set(prescription.items.values_list('pk', flat=True))
                submitted_item_ids = self.save_items(request, prescription)
                self.remove_items(prescription, existing_item_ids - set(submitted_item_ids))

                for document, original_name in valid_uploaded_documents:
                    LabDocument.objects.create(
                        visit=visit,
                        file=document,
                        original_name=original_name,
                        uploaded_by=request.user,
                    )

                if valid_uploaded_documents:
                    deferred_messages.append((
                        messages.SUCCESS,
                        f"{len(valid_uploaded_documents)} lab document(s) uploaded successfully.",
                    ))

                if is_completing or was_already_completed:
                    self.reduce_stock(prescription)
                if is_completing:
                    try:
                        generate_bill_from_visit(visit)
                    except Exception as exc:
                        logger.exception("Bill generation failed for visit %s", visit.pk)
                        raise _BillGenerationFailure(str(exc)) from exc
                    deferred_messages.append((messages.SUCCESS, "Bill generated successfully!"))
                elif was_already_completed or not any(request.POST.getlist("mix[]")):
                    try:
                        with transaction.atomic():
                            new_bill = generate_bill_from_visit(visit)
                    except Exception as exc:
                        logger.exception("Addon bill generation failed for visit %s", visit.pk)
                        deferred_messages.append((
                            messages.WARNING,
                            f"Addon bill could not be generated: {exc}",
                        ))
                    else:
                        if new_bill and new_bill.is_addon:
                            new_bill_generated = True
                            deferred_messages.append((messages.INFO, "Addon bill created for new medicines!"))

                appointment = visit.appointment
                if is_completing:
                    appointment.status = "completed"
                elif appointment.status != "completed":
                    appointment.status = "confirmed"
                appointment.save()

            for level, text in deferred_messages:
                messages.add_message(request, level, text)
        except _PrescriptionItemEditError as exc:
            preserve_form_data()
            messages.error(request, str(exc))
            return redirect('appointment:prescription', hid=hid)
        except _BillGenerationFailure as exc:
            preserve_form_data()
            messages.error(request, f"Bill could not be generated: {exc}")
            return redirect('appointment:prescription', hid=hid)

        if is_completing or new_bill_generated:
            from doctor import hashid as _hashid
            return redirect('billing:bill_detail', hid=_hashid.encode_id(visit.id))

        if appointment.appointment_date == timezone.now().date():
            return redirect("doctor:dashboard")
        return redirect("appointment:manage_appointments")


@login_required(login_url='login')
def appointment_detail(request, hid):
    appointment = get_object_or_404(
        Appointment.objects.select_related('patient', 'doctor__user', 'family_member'),
        pk=resolve_hid(hid), is_archived=False,
    )
    if appointment.patient.user_id != request.user.pk:
        return HttpResponseForbidden()
    visit = appointment.rx_visit
    prescription = None
    prescription_items = []
    prescription_therapies = []


    try:
        from doctor import hashid as _hashid
        canonical = _hashid.encode_id(appointment.id)
        if hid != canonical:
            return redirect('appointment:appointment_detail', hid=canonical)
    except Exception:
        pass

    if visit:
        prescription = Prescription.objects.filter(visit=visit).first()
        if prescription:
            items_qs = prescription.items.select_related(
                'medicine_variant',
                'medicine_variant__medicine'
            ).all()
            prescription_items = list(items_qs)
            prescription_therapies = list(
                prescription.therapies.exclude(status='cancelled').select_related('therapy').prefetch_related('session_records', 'materials__medicine__medicine').all()
            )

            for item in prescription_items:
                item.parsed_sevan_kaal_label = item.get_sevan_kaal_display()
                item.parsed_anupana = item.anupana

    default_doctor = get_default_doctor()

    clinic = ClinicSettings.get()
    address = ', '.join(filter(None, (clinic.address, clinic.city, clinic.state, clinic.pincode)))
    booked_on = appointment.created_at
    if not booked_on:
        booked_on = appointment.emails.filter(kind='booking_requested').order_by('created_at').values_list(
            'created_at', flat=True
        ).first()
    confirmed = appointment.status in ('confirmed', 'completed') or (
        appointment.status == 'cancelled' and appointment.emails.filter(kind='appointment_confirmed').exists()
    )
    return render(request, 'pdashboard/appointment_details.html', {
        'clinic_address': address,
        'patient_notes': appointment.notes if appointment.booked_by_id in (None, request.user.pk) else '',
        'booked_on': booked_on,
        'was_confirmed': confirmed,
        'appointment'       : appointment,
        'visit'             : visit,
        'prescription'      : prescription,
        'prescription_items': prescription_items,
        'prescription_therapies': prescription_therapies,
        'default_doctor'    : default_doctor,
        'doctor'            : appointment.doctor or default_doctor,
    })

# ─────────────────────────────────────────
# Print Prescription View
# ─────────────────────────────────────────

class VisitPrintForm(forms.Form):
    weight_kg = forms.DecimalField(required=False, min_value=Decimal('0.01'), max_digits=6, decimal_places=2)
    next_visit_date = forms.DateField(required=False, input_formats=['%Y-%m-%d'])


@login_required(login_url='login')
def print_prescription(request, hid):
    if InnerMember.objects.filter(user=request.user, role='biller').exists():
        return HttpResponseForbidden()
    visit_id = resolve_hid(hid)
    # Only an InnerMember with role == 'doctor', or the patient who owns the visit, may view this prescription.
    member = InnerMember.objects.filter(user=request.user).first()
    if member is not None:
        if member.role == 'doctor':
            visit = get_object_or_404(Visit, id=visit_id)
        else:
            return HttpResponseForbidden("You do not have permission to view this prescription.")
    elif hasattr(request.user, 'patient'):
        visit = get_object_or_404(Visit, id=visit_id, appointment__patient=request.user.patient)
    else:
        return HttpResponseForbidden("You do not have permission to view this prescription.")
        
    family_member = visit.appointment.family_member if visit.appointment else None
    patient_record = family_member or visit.patient
    if not patient_record.case_no:
        if member is None:
            return HttpResponseForbidden("Prescription unavailable.")
        if request.method == 'POST':
            return JsonResponse({'errors': {'case_no': ['Case No. is required.']}}, status=400)
        messages.error(request, 'Case No. is required.')
        return redirect('appointment:prescription', hid=hid)

    prescription = get_object_or_404(Prescription, visit=visit)
    if request.method == 'POST':
        if member is None:
            return HttpResponseForbidden()
        form = VisitPrintForm(request.POST)
        if not form.is_valid():
            return JsonResponse({'errors': form.errors}, status=400)
        changed = [name for name in form.fields if name in request.POST]
        for name in changed:
            setattr(visit, name, form.cleaned_data[name])
        if changed:
            visit.save(update_fields=[*changed, 'updated_at'])
        return JsonResponse({'saved': True})

    continuation_line, prescription_items = continuations.medicine_section(
        continuations.editor_items().filter(prescription=prescription).select_related(
            'continued_from__prescription', 'prescription__visit__appointment__family_member',
            'prescription__visit__patient',
        )
    )
    for item in prescription_items:
        doses = item.dose_parts
        item.print_qty = item.quantity_display
        item.print_times = ', '.join(
            label for label, count in zip(('Morning', 'Afternoon', 'Evening', 'Night'), doses)
            if count
        )
        item.print_meal = item.get_sevan_kaal_display()
        if not item.print_meal and ' (' in item.dosage:
            item.print_meal = dict(PrescriptionItem.SEVAN_KAAL_CHOICES).get(parse_dosage(item.dosage)[4])

    prescription_therapies = prescription.therapies.exclude(status='cancelled').select_related('therapy').prefetch_related('session_records', 'materials__medicine__medicine').all()
    
    def display_value(value):
        if value is None:
            return ''
        value = str(value).strip()
        if value.casefold() in {'', 'not specified', 'n/a', 'none'}:
            return ''
        return value

    patient_name = display_value(
        family_member.name if family_member else visit.patient.user.get_full_name()
    )
    patient_contact = display_value(visit.patient.phone)
    rx_date = visit.appointment.appointment_date if visit.appointment else timezone.localtime(visit.created_at).date()
    dob = patient_record.dob
    age = None
    if dob and dob <= rx_date:
        age = rx_date.year - dob.year - ((rx_date.month, rx_date.day) < (dob.month, dob.day))

    return render(request, 'appointment/prescription_print.html', {
        'rx_date': rx_date,
        'preprinted': 'prescription' in paper_defaults(request),
        'continuation_line': continuation_line,
        'can_fill_print_fields': member is not None,
        'age': age,
        'visit': visit,
        'prescription': prescription,
        'prescription_items': prescription_items,
        'prescription_therapies': prescription_therapies,
        'patient_record': patient_record,
        'patient_name': patient_name,
        'patient_contact': patient_contact,
    })

@login_required
@role_required('doctor')
def bulk_delete_appointments(request):
    if InnerMember.objects.filter(user=request.user, role='biller').exists():
        return HttpResponseForbidden()
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            appointment_ids = data.get('appointment_ids', [])
            if not appointment_ids:
                return JsonResponse({'success': False, 'error': 'No appointments selected.'})
            
            # Resolve hashids if necessary, or assume they are raw DB ids if the frontend sends the DB IDs. 
            # In manage_appointments.html, appointment.id|hid is used. Let's assume the frontend sends hashids.
            decoded_ids = []
            for hid in appointment_ids:
                app_id = resolve_hid(hid)
                if app_id:
                    decoded_ids.append(app_id)
            
            if not decoded_ids:
                return JsonResponse({'success': False, 'error': 'Invalid appointment IDs.'})

            # Single-doctor clinic: delete the selected active appointments.
            appointments = Appointment.objects.filter(id__in=decoded_ids, is_archived=False)
            actual_count = appointments.count()
            appointments.delete()
            return JsonResponse({'success': True, 'message': f'{actual_count} appointment(s) deleted successfully.'})
        except Exception as e:
            logger.error(f"Error in bulk delete appointments: {e}")
            return JsonResponse({'success': False, 'error': 'An error occurred during deletion.'})
    return JsonResponse({'success': False, 'error': 'Invalid request method.'}, status=405)
