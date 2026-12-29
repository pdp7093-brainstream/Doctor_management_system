import json
import logging
import random
import re
import string
from uuid import uuid4
from datetime import date, timedelta

from django.shortcuts import render, redirect, get_object_or_404
from django.db import OperationalError, ProgrammingError, transaction
from django.contrib.auth import authenticate, login, logout as auth_logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.views.decorators.cache import never_cache
from django.views import View
from .decorators import role_required, owner_required
from .models import HelpTopic, InnerMember
from .utils import get_default_doctor
from appointment.models import Appointment, LabDocument, PatientUploadedDocument, PatientOldDocument
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_protect
from django.http import JsonResponse
from notifications.emails import appointment_email, send, staff_invite
from accounts.services.case_numbers import validate_case_number
from accounts.models import Patient
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db.models import Avg, Count, F, Q
from medicine.models import MedicineVariant
from therapy.models import PrescriptionTherapy, TherapySession
from django.core.paginator import Paginator
from accounts.models import FamilyMember
from accounts.emails import send_welcome_email
from appointment.file_validation import MAX_DOCUMENT_UPLOAD_SIZE, validate_uploaded_document

logger = logging.getLogger(__name__)


@login_required
@require_POST
@csrf_protect
def update_case_no(request, person_type, hid):
    if not InnerMember.objects.filter(user=request.user, role='doctor').exists():
        return JsonResponse({'ok': False, 'error': 'Forbidden.'}, status=403)
    return JsonResponse({'ok': False, 'error': 'Edit the patient or family member to change the case number.'}, status=403)


def login_view(request):
    request.session.pop("_doctor_logout_redirect", None)
    patient_logged_in = request.user.is_authenticated and Patient.objects.filter(user=request.user).exists()
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        
        # Pre-check for pending approval
        try:
            pending_user = User.objects.get(username=username)
            if not pending_user.is_active and InnerMember.objects.filter(user=pending_user).exists():
                return render(request, 'doctor/login.html', {'error': 'Your account is pending approval by the clinic owner.'})
        except User.DoesNotExist:
            pass

        user = authenticate(request, username=username, password=password)

        if user is not None:
            try:
                member = InnerMember.objects.get(user=user)
                role = member.role
            except InnerMember.DoesNotExist:
                return render(request, 'doctor/login.html', {'error': 'Role not assigned'})
            
            login(request, user)

            if role == 'doctor':
                return redirect('doctor:dashboard')
            elif role == 'biller':
                return redirect('appointment:manage_appointments')
            else:
                return redirect('billing:bill_list')
        else:
            return render(request, 'doctor/login.html', {'error': 'Invalid credentials'})

    return render(request, 'doctor/login.html', {'patient_logged_in': patient_logged_in})

@never_cache
def forgot_password(request):
    username = request.POST.get('username', '').strip() if request.method == 'POST' else ''
    error = None
    success = None
    show_otp_form = False

    if request.method == 'POST':
        otp = request.POST.get('otp', '').strip()
        new_password = request.POST.get('new_password', '')
        confirm_password = request.POST.get('confirm_password', '')

        if otp or new_password or confirm_password:
            # OTP validation + password reset stage
            session_otp = request.session.get('doctor_reset_otp')
            user_id = request.session.get('doctor_reset_user_id')

            if not username:
                error = 'Username is required.'
                show_otp_form = True
            elif not session_otp or not user_id:
                error = 'OTP session expired. Request a new OTP.'
            elif not otp:
                error = 'OTP is required.'
                show_otp_form = True
            elif otp != str(session_otp):
                error = 'Invalid OTP. Please try again.'
                show_otp_form = True
            elif not new_password or not confirm_password:
                error = 'New password and confirm password are required.'
                show_otp_form = True
            elif new_password != confirm_password:
                error = 'Passwords do not match.'
                show_otp_form = True
            else:
                if len(new_password) < 8:
                    error = 'Password must be at least 8 characters long.'
                    show_otp_form = True
                elif not re.search(r'[A-Z]', new_password):
                    error = 'Password must contain at least one uppercase letter.'
                    show_otp_form = True
                elif not re.search(r'[a-z]', new_password):
                    error = 'Password must contain at least one lowercase letter.'
                    show_otp_form = True
                elif not re.search(r'[0-9]', new_password):
                    error = 'Password must contain at least one number.'
                    show_otp_form = True
                elif not re.search(r'[!@#$%^&*(),.?":{}|<>]', new_password):
                    error = 'Password must contain at least one special character.'
                    show_otp_form = True
                else:
                    try:
                        user = User.objects.get(id=user_id)
                        user.set_password(new_password)
                        user.save()
                        request.session.pop('doctor_reset_otp', None)
                        request.session.pop('doctor_reset_user_id', None)
                        success = 'Password reset successful. Please login with your new password.'
                    except User.DoesNotExist:
                        error = 'Account no longer exists.'
        else:
            # Request OTP stage
            if not username:
                error = 'Username is required.'
            else:
                try:
                    user = User.objects.get(username=username)
                    InnerMember.objects.get(user=user)

                    if not user.email:
                        error = 'User does not have an email address. Contact admin.'
                    else:
                        otp = str(random.randint(100000, 999999))
                        request.session['doctor_reset_otp'] = otp
                        request.session['doctor_reset_user_id'] = user.id
                        show_otp_form = True

                        if send('reset_otp', user.email, {'otp': otp}):
                            success = 'OTP has been sent to your registered email address. Check your inbox.'
                        else:
                            request.session.pop('doctor_reset_otp', None)
                            request.session.pop('doctor_reset_user_id', None)
                            show_otp_form = False
                            error = 'Unable to send OTP email. Please try again later.'

                except User.DoesNotExist:
                    error = 'Invalid username.'
                except InnerMember.DoesNotExist:
                    error = 'Account is not a clinic doctor/staff.'
                except Exception as exc:
                    logger.exception('forgot_password email send failed: %s', exc)
                    error = 'Unable to send OTP email. Please try again later.'

    return render(request, 'doctor/forgot_password.html', {
        'error': error,
        'success': success,
        'show_otp_form': show_otp_form,
        'username': username,
    })

# Logout 
def logout_view(request):
    auth_logout(request)
    request.session["_doctor_logout_redirect"] = True
    messages.success(request, 'You have been logged out.')
    return redirect('doctor:login')

def _clinic_sessions_due(today):
    courses = (
        PrescriptionTherapy.objects.filter(status='active')
        .exclude(pk__in=TherapySession.objects.filter(date=today).exclude(
            status=TherapySession.STATUS_SCHEDULED).values('prescription_therapy_id'))
        .annotate(done=Count('session_records', filter=Q(session_records__status=TherapySession.STATUS_DONE)))
        .filter(done__lt=F('total_sessions'))
        .select_related('prescription__visit__patient__user', 'prescription__visit__appointment__family_member', 'therapy')
        .order_by('start_date', 'pk')
    )
    scheduled = set(TherapySession.objects.filter(
        date=today, status=TherapySession.STATUS_SCHEDULED).values_list('prescription_therapy_id', flat=True))
    due = []
    for course in courses:
        visit = course.prescription.visit
        appointment = visit.appointment
        if course.start_time:
            if course.pk not in scheduled:
                continue
        else:
            start = course.start_date or (appointment.appointment_date if appointment else timezone.localdate(visit.created_at))
            days = (today - start).days
            if days < 0:
                continue
            if course.frequency == course.FREQUENCY_ALTERNATE and days % 2:
                continue
            if course.frequency == course.FREQUENCY_WEEKLY and days % 7:
                continue
            # Twice weekly follows the start weekday and three days later.
            if course.frequency == course.FREQUENCY_TWICE_WEEK and days % 7 not in (0, 3):
                continue
        user = visit.patient.user
        name = appointment.family_member.name if appointment and appointment.family_member else user.get_full_name() or user.username
        due.append((name, course.therapy.name))
    return due


@method_decorator([never_cache, role_required("doctor")], name="dispatch")
class DashboardView(View):
    def get(self, request):
        today  = timezone.localdate()
        doctor = request.user.innermember
        appointments = Appointment.visible_to_staff(doctor)
        today_appointments_qs = appointments.filter(appointment_date=today).exclude(status='cancelled').select_related(
            'patient__user', 'family_member', 'doctor__user', 'booked_by'
        ).prefetch_related('visit_set').order_by('time_slot')

        today_appointments = list(today_appointments_qs)
        rx_priority = {'in_progress': 0, 'pending': 1, 'done': 2, None: 3}
        today_appointments.sort(key=lambda appointment: (rx_priority[appointment.rx_state], appointment.time_slot))
        total_today = len(today_appointments)
        remaining_today = sum(appointment.rx_state != 'done' for appointment in today_appointments)
        upcoming = appointments.filter(
            appointment_date__gt=today, appointment_date__lte=today + timedelta(days=7),
            status__in=('pending', 'confirmed'),
        ).select_related('patient__user', 'family_member').prefetch_related('visit_set').order_by(
            'appointment_date', 'time_slot', 'pk'
        )[:5]
        sessions = _clinic_sessions_due(today)

        context = {
            'today_columns': ('Patient', 'Relation', 'Booked By', 'Time', 'Status', 'Action'),
            'today_appointments'  : today_appointments,
            'total'               : total_today,
            'remaining_today'     : remaining_today,
            'rx_done_today'       : total_today - remaining_today,
            'pending_requests': appointments.filter(status='pending').count(),
            'upcoming': upcoming,
            'sessions_due': len(sessions),
            'first_sessions': sessions[:3],
            'low_stock_count': MedicineVariant.objects.filter(
                stock__lte=F('low_stock_alert'), medicine__is_active=True,
            ).count(),
        }
        return render(request, 'doctor/dashboard.html', context)

@never_cache
@login_required
@role_required('doctor')
@require_POST
def cancel_appointment(request, hid):
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        payload = {}

    reason = (payload.get('cancellation_reason') or "").strip()
    if not reason:
        return JsonResponse({'success': False, 'error': 'Cancellation reason is required.'}, status=400)

    try:
        from doctor import hashid as _hashid
        appointment_id = _hashid.decode_hash(str(hid))
    except Exception:
        # Fallback to plain id if it's purely digits and decoding failed, or return error
        if isinstance(hid, str) and hid.isdigit():
            appointment_id = int(hid)
        else:
            return JsonResponse({'success': False, 'error': 'Invalid appointment ID.'}, status=400)

    doctor = InnerMember.objects.get(user=request.user)
    appointment = get_object_or_404(
        Appointment.objects.select_related('doctor'),
        id=appointment_id,
        is_archived=False
    )

    if appointment.status == 'cancelled':
        return JsonResponse({'success': False, 'error': 'Appointment is already cancelled.'}, status=400)

    if appointment.status == 'completed':
        return JsonResponse({'success': False, 'error': 'Completed appointments cannot be cancelled.'}, status=400)

    if appointment.doctor is not None and appointment.doctor != doctor:
        return JsonResponse({'success': False, 'error': 'You do not have permission to cancel this appointment.'}, status=403)

    appointment.status = 'cancelled'
    appointment.cancellation_reason = reason
    appointment.save(update_fields=['status', 'cancellation_reason'])
    appointment_email(appointment, 'appointment_cancelled')

    today = timezone.localdate()
    doctor = request.user.innermember
    today_appointments = Appointment.objects.filter(
        appointment_date=today,
        is_archived=False,
    ).filter(Q(doctor=doctor) | Q(doctor__isnull=True)).exclude(
        status='cancelled'
    ).prefetch_related('visit_set')
    today_rows = list(today_appointments)
    today_counts = {
        'total': len(today_rows),
        'remaining_today': sum(appointment.rx_state != 'done' for appointment in today_rows),
    }
    
    return JsonResponse({
        'success': True,
        'status': appointment.get_status_display(),
        'status_raw': appointment.status,
        'total': today_counts['total'],
        'remaining_today': today_counts['remaining_today'],
    })


@never_cache
@login_required
@role_required('doctor')
def billing(request):
     return render(request, 'doctor/billing.html')

@never_cache
@role_required('doctor')
def manage_patients(request):
    search = request.GET.get('search', '').strip()
    selected_login_status = request.GET.get('login_status', '').strip().lower()
    if selected_login_status == 'no_login':
        selected_login_status = 'none'
    if selected_login_status not in {'active', 'invited', 'none'}:
        selected_login_status = ''

    selected_phone = request.GET.get('phone', '').strip().lower()
    if selected_phone not in {'has_phone', 'no_phone'}:
        selected_phone = ''

    selected_gender = request.GET.get('gender', '').strip().lower()
    if selected_gender not in {'male', 'female', 'other'}:
        selected_gender = ''

    selected_letter = request.GET.get('letter', '').strip().upper()
    if len(selected_letter) != 1 or selected_letter not in string.ascii_uppercase:
        selected_letter = ''

    # Exclude patients whose user account belongs to any staff (doctor, biller, etc.)
    patients = Patient.objects.select_related('user').exclude(user__innermember__isnull=False)
    family_members = FamilyMember.objects.select_related('patient__user').exclude(patient__user__innermember__isnull=False)

    combined = []

    # Main Patients
    for p in patients:
        full_name = f"{p.user.first_name} {p.user.last_name}".strip() or (p.user.get_full_name() or p.user.username)
        combined.append({
            'id': p.id,
            'name': full_name,
            'phone': p.phone,
            'gender': p.gender,
            'type': 'main',
            'email': p.user.email,
            'login_status': p.login_status,
            'invite_sent_at': p.invite_sent_at,
            'case_no': p.case_no,
        })

    # Family Members (as patients)
    for f in family_members:
        combined.append({
            'id': f.id,
            'name': f.name,
            'phone': f.phone or f.patient.phone,
            'family_of': f.patient.user.get_full_name() or f.patient.user.username,
            'account_phone': f.patient.phone,
            'gender': f.gender,
            'type': 'family',
            'login_status': 'none',
            'case_no': f.case_no,
        })

    # Filters
    if selected_login_status:
        combined = [p for p in combined if p.get('login_status') == selected_login_status]

    if selected_phone == 'has_phone':
        combined = [p for p in combined if p.get('phone') and str(p['phone']).strip()]
    elif selected_phone == 'no_phone':
        combined = [p for p in combined if not (p.get('phone') and str(p['phone']).strip())]

    if selected_gender:
        combined = [p for p in combined if (p.get('gender') or '').strip().lower() == selected_gender]

    if selected_letter:
        combined = [p for p in combined if (p.get('name') or '').strip()[:1].upper() == selected_letter]

    # Sorting (important UX)
    combined = sorted(combined, key=lambda x: x['name'].lower())

    if search:
        search_lower = search.lower()
        combined = [
            patient for patient in combined
            if search_lower in patient['name'].lower()
            or search_lower in (patient.get('phone') or '').lower()
            or search_lower in (patient.get('account_phone') or '')
            or search_lower in (patient.get('case_no') or '').lower()
        ]

    paginator = Paginator(combined, 10)
    page_obj = paginator.get_page(request.GET.get('page'))

    login_status_labels = {'active': 'Active', 'invited': 'Invited', 'none': 'No login'}
    phone_labels = {'has_phone': 'Has phone', 'no_phone': 'No phone'}
    gender_labels = {'male': 'Male', 'female': 'Female', 'other': 'Other'}

    chip_values = [
        ('login_status', selected_login_status, 'Login status: ' + login_status_labels.get(selected_login_status, '')),
        ('phone', selected_phone, 'Phone: ' + phone_labels.get(selected_phone, '')),
        ('gender', selected_gender, 'Gender: ' + gender_labels.get(selected_gender, selected_gender.capitalize())),
        ('letter', selected_letter, 'First letter: ' + selected_letter),
    ]

    filter_chips = []
    for key, value, label in chip_values:
        if value:
            params = request.GET.copy()
            params.pop(key, None)
            params.pop('page', None)
            query = params.urlencode()
            filter_chips.append({
                'label': label,
                'url': '?' + query if query else request.path,
            })

    clear_params = request.GET.copy()
    for key, _, _ in chip_values:
        clear_params.pop(key, None)
    clear_params.pop('page', None)
    clear_query = clear_params.urlencode()
    clear_filters_url = ('?' + clear_query) if clear_query else request.path

    pagination_params = request.GET.copy()
    pagination_params.pop('page', None)

    return render(request, 'doctor/manage_patients.html', {
        'patients': page_obj,
        'page_obj': page_obj,
        'search': search,
        'selected_login_status': selected_login_status,
        'selected_phone': selected_phone,
        'selected_gender': selected_gender,
        'selected_letter': selected_letter,
        'alphabet': list(string.ascii_uppercase),
        'active_filter_count': len(filter_chips),
        'filter_chips': filter_chips,
        'clear_filters_url': clear_filters_url,
        'pagination_query': pagination_params.urlencode(),
    }) 


@never_cache
@role_required('doctor')
def view_patient_dynamic(request, type, hid):

    # decode hashed id into integer id
    from . import hashid as _hashid
    try:
        id = _hashid.decode_hash(hid)
    except Exception:
        # invalid hash → 404
        return get_object_or_404(Patient, id=0)  # will raise 404

    if type == 'main':
        patient = get_object_or_404(Patient, id=id)
        family_members = FamilyMember.objects.filter(patient=patient)
        lab_documents = LabDocument.objects.filter(
            visit__patient=patient
        ).select_related(
            'visit__appointment',
            'visit__appointment__family_member',
            'visit__doctor__user',
        )
        try:
            uploaded_documents = list(
                PatientUploadedDocument.objects.filter(
                    patient=patient
                ).select_related('family_member', 'uploaded_by')
            )
        except (ProgrammingError, OperationalError):
            uploaded_documents = []

        # paginate documents (5 per page)
        lab_paginator = Paginator(lab_documents, 5)
        lab_page = lab_paginator.get_page(request.GET.get('lab_page'))

        upload_paginator = Paginator(uploaded_documents, 5)
        upload_page = upload_paginator.get_page(request.GET.get('upload_page'))

        # fetch appointments for the main patient
        appointments = Appointment.objects.filter(patient=patient, family_member__isnull=True).order_by('-appointment_date', '-time_slot')
        from appointment.models import Visit
        visits = Visit.objects.filter(appointment__in=appointments).select_related('appointment').prefetch_related('prescription__items').order_by('-appointment__appointment_date', '-appointment__time_slot')
        appt_paginator = Paginator(appointments, 5)
        appt_page = appt_paginator.get_page(request.GET.get('appt_page'))

        old_documents = PatientOldDocument.objects.filter(patient=patient, family_member__isnull=True)
        old_doc_paginator = Paginator(old_documents, 5)
        old_doc_page = old_doc_paginator.get_page(request.GET.get('old_doc_page'))

        return render(request, 'doctor/view_patient.html', {
            'patient': patient,
            'family_members': family_members,
            'is_family': False,
            'lab_page_obj': lab_page,
            'uploaded_page_obj': upload_page,
            'appt_page_obj': appt_page,
            'visits': visits,
            'old_doc_page_obj': old_doc_page,
        })

    else:
        member = get_object_or_404(FamilyMember, id=id)
        lab_documents = LabDocument.objects.filter(
            visit__patient=member.patient
        ).select_related(
            'visit__appointment',
            'visit__appointment__family_member',
            'visit__doctor__user',
        )
        try:
            uploaded_documents = list(
                PatientUploadedDocument.objects.filter(
                    patient=member.patient
                ).select_related('family_member', 'uploaded_by')
            )
        except (ProgrammingError, OperationalError):
            uploaded_documents = []

        # paginate documents (5 per page)
        lab_paginator = Paginator(lab_documents, 5)
        lab_page = lab_paginator.get_page(request.GET.get('lab_page'))

        upload_paginator = Paginator(uploaded_documents, 5)
        upload_page = upload_paginator.get_page(request.GET.get('upload_page'))

        # fetch appointments for the family member
        appointments = Appointment.objects.filter(family_member=member).order_by('-appointment_date', '-time_slot')
        from appointment.models import Visit
        visits = Visit.objects.filter(appointment__in=appointments).select_related('appointment').prefetch_related('prescription__items').order_by('-appointment__appointment_date', '-appointment__time_slot')
        appt_paginator = Paginator(appointments, 5)
        appt_page = appt_paginator.get_page(request.GET.get('appt_page'))

        old_documents = PatientOldDocument.objects.filter(family_member=member)
        old_doc_paginator = Paginator(old_documents, 5)
        old_doc_page = old_doc_paginator.get_page(request.GET.get('old_doc_page'))

        return render(request, 'doctor/view_patient.html', {
            'member': member,
            'parent': member.patient,
            'family_members': member.patient.members.all(),
            'is_family': True, 'member_hid': hid,
            'lab_page_obj': lab_page,
            'uploaded_page_obj': upload_page,
            'appt_page_obj': appt_page,
            'visits': visits,
            'old_doc_page_obj': old_doc_page,
        })
    
@never_cache
@role_required('doctor')
@require_POST
def send_patient_invite(request, hid):
    from . import hashid as _hashid
    from accounts.services.invites import send_patient_invite_email

    try:
        patient_id = _hashid.decode_hash(hid)
    except Exception:
        return get_object_or_404(Patient, id=0)
    patient = get_object_or_404(Patient.objects.select_related('user'), pk=patient_id)
    return_to = request.POST.get('next', '')
    if not url_has_allowed_host_and_scheme(return_to, {request.get_host()}, require_https=request.is_secure()):
        return_to = reverse('doctor:manage_patients')

    status, email = send_patient_invite_email(patient, request, request.user)
    if status == 'sent':
        messages.success(request, f'Login invite sent to {email}.')
    elif status == 'recent':
        messages.error(request, 'Please wait 2 minutes before sending another invite.')
    elif status == 'no_email':
        messages.error(request, 'Add an email address before sending a login invite.')
    elif status == 'active':
        messages.error(request, 'This patient already has an active login.')
    elif status == 'invalid_email':
        messages.error(request, 'Enter a valid email address before sending a login invite.')
    else:
        messages.error(request, 'The login invite could not be sent. Please try again.')
    return redirect(return_to)


@never_cache
@role_required('doctor')
@transaction.atomic
def edit_patient(request, hid):
    from . import hashid as _hashid
    from accounts.services.invites import send_patient_invite_email
    try:
        patient_id = _hashid.decode_hash(hid)
    except Exception:
        return get_object_or_404(Patient, id=0)

    patient = get_object_or_404(Patient, pk=patient_id)

    if request.method == 'POST':
        try:
            case_no = validate_case_number(request.POST.get('case_no', patient.case_no), patient)
        except ValidationError as exc:
            return render(request, 'doctor/edit_patient.html', {
                'patient': patient, 'form_data': request.POST, 'case_no_error': exc.message,
            })


        name      = request.POST.get('name', '').strip()
        email     = request.POST.get('email', '').strip().lower()
        email_was_empty = not (patient.user.email or '').strip()
        active_login = patient.login_status == 'active'
        if active_login:
            email = patient.user.email
        dob       = request.POST.get('dob')
        gender    = request.POST.get('gender')
        phone     = (request.POST.get('phone') or '').strip()
        if phone.lower() == 'none':
            phone = ''
        bld_grop  = request.POST.get('bld_grop')
        address   = request.POST.get('address')

        if not active_login and email:
            try:
                validate_email(email)
            except ValidationError:
                messages.error(request, 'Enter a valid email address.')
                return render(request, 'doctor/edit_patient.html', {
                    'patient': patient,
                    'form_data': request.POST,
                })

        # EMAIL DUPLICATE CHECK
        if not active_login and email and User.objects.filter(
            Q(email__iexact=email) | Q(username__iexact=email)
        ).exclude(pk=patient.user.pk).exists():
            messages.error(request, 'Email already in use.')
            return render(request, 'doctor/edit_patient.html', {
                'patient': patient,
                'form_data': request.POST,
            })

        #  PHONE DUPLICATE CHECK
        if phone and Patient.objects.filter(phone=phone).exclude(pk=patient.pk).exists():
            messages.error(request, 'This phone number is already used by another patient.')
            return render(request, 'doctor/edit_patient.html', {
                'patient': patient,
                'form_data': request.POST,
            })

        #  UPDATE USER
        if name:
            name_parts = name.split(' ', 1)
            patient.user.first_name = name_parts[0]
            patient.user.last_name = name_parts[1] if len(name_parts) > 1 else ''
        if not active_login:
            if email:
                if email_was_empty:
                    patient.user.set_unusable_password()
                patient.user.email = email
                patient.user.username = email
            else:
                patient.user.email = ''
                if not patient.user.username.startswith('pt-'):
                    generated_username = f"pt-{phone}" if phone else f"pt-{uuid4().hex}"
                    if User.objects.filter(username__iexact=generated_username).exclude(pk=patient.user.pk).exists():
                        generated_username = f"pt-{uuid4().hex}"
                        while User.objects.filter(username__iexact=generated_username).exclude(pk=patient.user.pk).exists():
                            generated_username = f"pt-{uuid4().hex}"
                    patient.user.username = generated_username
        patient.user.save()

        # UPDATE PATIENT
        patient.phone     = phone or None
        patient.address   = address
        patient.dob       = dob if dob else None
        patient.gender    = gender
        patient.bld_grop  = bld_grop
        patient.case_no = case_no
        patient.save()

        if request.POST.get('send_login_invite') == 'on' and not active_login and email:
            invite_status, invite_email = send_patient_invite_email(patient, request, request.user)
            if invite_status == 'sent':
                messages.success(request, f'Patient updated and login invite sent to {invite_email}')
            elif invite_status == 'recent':
                messages.warning(request, 'Patient updated. Invite was sent recently, try again in a minute.')
            elif invite_status == 'active':
                messages.error(request, 'Patient updated, but this patient already has an active login.')
            elif invite_status == 'invalid_email':
                messages.error(request, 'Patient updated, but the email address is invalid and the invite was not sent.')
            elif invite_status == 'error':
                messages.error(request, 'Patient updated, but the login invite could not be sent. Please try again.')

        return redirect('doctor:manage_patients')

    return render(request, 'doctor/edit_patient.html', {
        'patient': patient
    })

@never_cache
@role_required('doctor')
def delete_patient(request, hid):
    from . import hashid as _hashid
    try:
        patient_id = _hashid.decode_hash(hid)
    except Exception:
        return get_object_or_404(Patient, id=0)

    patient = get_object_or_404(Patient, pk=patient_id)

    if request.method == 'POST':
        patient.user.delete()

    return redirect('doctor:manage_patients')

# doctor/views.py - replaced add_patient view

@never_cache
@role_required('doctor')
@transaction.atomic
def add_patient(request):
    all_patients = Patient.objects.all().select_related('user').order_by('user__first_name')

    if request.method == 'POST':
        name      = request.POST.get('name', '').strip()
        email     = request.POST.get('email', '').strip().lower()
        dob       = request.POST.get('dob')
        gender    = request.POST.get('gender')
        phone     = (request.POST.get('phone') or '').strip()
        if phone.lower() == 'none':
            phone = ''
        bld_grop  = request.POST.get('bld_grop')
        address   = request.POST.get('address')
        parent_id = request.POST.get('parent_patient')
        relation  = request.POST.get('relation', '').strip()

        try:
            case_no = validate_case_number(request.POST.get('case_no'))
        except ValidationError as exc:
            return render(request, 'doctor/add_patient.html', {
                'patients': all_patients, 'form_data': request.POST, 'case_no_error': exc.message,
                'selected_parent': all_patients.filter(pk=parent_id).first() if parent_id and parent_id.isdigit() else None,
            })

        if not name:

            return render(request, 'doctor/add_patient.html', {'patients': all_patients})

        # ── Case 1: Parent selected → create only FamilyMember ──────────
        if parent_id and relation:
            try:
                parent_patient = Patient.objects.get(id=parent_id)

                # Duplicate check
                if FamilyMember.objects.filter(
                    patient=parent_patient,
                    name__iexact=name,
                    relation__iexact=relation
                ).exists():
                    messages.error(
                        request,
                        'A family member with this name and relation already exists for this patient.',
                    )
                    return render(request, 'doctor/add_patient.html', {
                        'patients': all_patients,
                        'form_data': request.POST,
                        'selected_parent': parent_patient,
                    })

                FamilyMember.objects.create(
                    patient  = parent_patient,
                    case_no  = case_no,
                    name     = name,
                    relation = relation,
                    phone    = phone or None,  # optional — parent ka nahi, jo dala woh
                    gender   = gender or None,
                    dob      = dob or None,
                    bld_grop = bld_grop or None,
                )

                messages.success(request, 'Patient added successfully.')
                return redirect('doctor:manage_patients')

            except Patient.DoesNotExist:
               
                return render(request, 'doctor/add_patient.html', {'patients': all_patients})

        # ── Case 2: No parent → Create Main Patient (User + Patient) ────
        if email:
            try:
                validate_email(email)
            except ValidationError:
                messages.error(request, 'Enter a valid email address.')
                return render(request, 'doctor/add_patient.html', {
                    'patients': all_patients,
                    'form_data': request.POST,
                })

            if User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists():
                messages.error(request, 'Email already in use.')
                return render(request, 'doctor/add_patient.html', {
                    'patients': all_patients,
                    'form_data': request.POST,
                })

        name_parts = name.split(' ', 1)
        first_name = name_parts[0]
        last_name  = name_parts[1] if len(name_parts) > 1 else ''

        if email:
            username = email
        else:
            username = f'pt-{phone}' if phone else f'pt-{uuid4().hex}'
            if User.objects.filter(username__iexact=username).exists():
                username = f'pt-{uuid4().hex}'
                while User.objects.filter(username__iexact=username).exists():
                    username = f'pt-{uuid4().hex}'

        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username   = username,
                    email      = email,
                    first_name = first_name,
                    last_name  = last_name,
                )
                user.set_unusable_password()
                user.save()
                # The Patient object is auto-created via a post_save signal on the User model.
                # So we fetch it and update it, rather than creating a duplicate.
                patient = user.patient
                patient.case_no = case_no
                patient.phone    = phone or None
                patient.address  = address
                patient.dob      = dob or None
                patient.gender   = gender or None
                patient.bld_grop = bld_grop or None
                patient.save()

            if email:
                send_welcome_email(request, user, phone=phone, added_by_clinic=True)
            messages.success(request, 'Patient added successfully.')
            return redirect('doctor:manage_patients')

        except Exception as exc:
            logger.exception("add_patient failed for name=%r phone=%r by user=%s: %s", name, phone, request.user.username, exc)
            messages.error(request, 'Failed to create patient. Please try again.')
            return render(request, 'doctor/add_patient.html', {'patients': all_patients})

    return render(request, 'doctor/add_patient.html', {'patients': all_patients})


# ─────────────────────────────────────────
# Staff List (billers only)
# ─────────────────────────────────────────

@never_cache
@role_required('doctor')
def staff_view(request):
    billers = InnerMember.objects.filter(role='biller').select_related('user')
    doctors = InnerMember.objects.filter(role='doctor', user__is_active=True).select_related('user')
    pending_doctors = InnerMember.objects.filter(role='doctor', user__is_active=False).select_related('user')
    is_owner = hasattr(request.user, 'innermember') and request.user.innermember.is_owner
    return render(request, 'doctor/staff.html', {
        'billers': billers,
        'doctors': doctors,
        'pending_doctors': pending_doctors,
        'is_owner': is_owner,
    })

# ─────────────────────────────────────────
# Add Staff (biller)
# ─────────────────────────────────────────

@never_cache
@role_required('doctor')
def add_staff(request):

    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'error': 'Invalid method'
        }, status=405)

    try:
        data = json.loads(request.body)

        name     = data.get('name', '').strip()
        username = data.get('username', '').strip()
        phone    = data.get('phone', '').strip()
        email    = data.get('email', '').strip().lower()
        password = data.get('password', '').strip()

        # Validation
        if not name or not username or not password:
            return JsonResponse({
                'success': False,
                'error': 'Name, username and password are required.'
            }, status=400)

        if User.objects.filter(username=username).exists():
            return JsonResponse({
                'success': False,
                'error': 'Username already taken.'
            }, status=400)

        if email and User.objects.filter(email__iexact=email).exists():
            return JsonResponse({
                'success': False,
                'error': 'Email already in use.'
            }, status=400)

        # Split Name
        parts = name.split(' ', 1)

        first_name = parts[0]
        last_name  = parts[1] if len(parts) > 1 else ''

        # Atomic Transaction
        with transaction.atomic():

            user = User.objects.create_user(
                username=username,
                password=password,
                email=email,
                first_name=first_name,
                last_name=last_name,
            )

            member = InnerMember.objects.create(
                user=user,
                role='biller',
                phone=phone,
            )
            staff_invite(user)

        return JsonResponse({
            'success': True,
            'staff': {
                'id': member.id,
                'name': user.get_full_name() or username,
                'username': user.username,
                'email': user.email,
                'phone': member.phone,
                'active': user.is_active,
            }
        })

    except json.JSONDecodeError:
        return JsonResponse({
            'success': False,
            'error': 'Invalid JSON data.'
        }, status=400)

    except Exception as exc:
        logger.exception("add_staff failed: %s", exc)
        return JsonResponse({
            'success': False,
            'error': 'An unexpected error occurred. Please try again.'
        }, status=500)

# ─────────────────────────────────────────
# Edit Staff
# ─────────────────────────────────────────

@never_cache
@role_required('doctor')
def edit_staff(request, member_id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Invalid method'})

    try:
        member = get_object_or_404(InnerMember, id=member_id, role__in=['biller', 'doctor'])
        data   = json.loads(request.body)
        is_owner = request.user.innermember.is_owner

        if member.role == 'doctor' and not is_owner:
            return JsonResponse({'success': False, 'error': 'Only the clinic owner can edit doctors.'}, status=403)
        if 'is_default_doctor' in data:
            if not is_owner or member.role != 'doctor':
                return JsonResponse({'success': False, 'error': 'Only the clinic owner can set the default doctor.'}, status=403)
            member.is_default_doctor = data['is_default_doctor'] is True

        name     = data.get('name', '').strip()
        email    = data.get('email', '').strip()
        phone    = data.get('phone', '').strip()
        is_active = data.get('is_active', True)

        if not name:
            return JsonResponse({'success': False, 'error': 'Name is required.'})

        # Email uniqueness check (exclude self)
        if email and User.objects.filter(email=email).exclude(pk=member.user.pk).exists():
            return JsonResponse({'success': False, 'error': 'Email already in use by another user.'})

        parts = name.split(' ', 1)
        member.user.first_name = parts[0]
        member.user.last_name  = parts[1] if len(parts) > 1 else ''
        member.user.email      = email
        member.user.is_active  = is_active
        member.user.save()

        member.phone = phone
        member.save()

        return JsonResponse({'success': True})

    except Exception as exc:
        logger.exception("edit_staff id=%s failed: %s", member_id, exc)
        return JsonResponse({'success': False, 'error': 'An unexpected error occurred.'})


# ─────────────────────────────────────────
# Reset Staff Password
# ─────────────────────────────────────────

@never_cache
@role_required('doctor')
def reset_staff_password(request, member_id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Invalid method'})

    try:
        member   = get_object_or_404(InnerMember, id=member_id, role='biller')
        data     = json.loads(request.body)
        password = data.get('password', '').strip()

        if not password or len(password) < 6:
            return JsonResponse({'success': False, 'error': 'Password must be at least 6 characters.'})

        # make_password uses hashed format, set_password does the same
        member.user.set_password(password)   # auto hashes
        member.user.save()

        return JsonResponse({'success': True})

    except Exception as exc:
        logger.exception("reset_staff_password id=%s failed: %s", member_id, exc)
        return JsonResponse({'success': False, 'error': 'An unexpected error occurred.'})


# ─────────────────────────────────────────
# Delete Staff
# ─────────────────────────────────────────

@never_cache
@role_required('doctor')
def delete_staff(request, member_id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Invalid method'})

    try:
        member = get_object_or_404(InnerMember, id=member_id, role='biller')
        member.user.delete()   # cascades → InnerMember will also be deleted
        return JsonResponse({'success': True})

    except Exception as exc:
        logger.exception("delete_staff id=%s failed: %s", member_id, exc)
        return JsonResponse({'success': False, 'error': 'An unexpected error occurred.'})

@never_cache
@role_required('doctor')
@transaction.atomic
def edit_family(request, hid):
    from . import hashid as _hashid
    try:
        member_id = _hashid.decode_hash(hid)
    except Exception:
        return get_object_or_404(FamilyMember, id=0)

    member = get_object_or_404(FamilyMember, id=member_id)

    if request.method == 'POST':
        try:
            case_no = validate_case_number(request.POST.get('case_no', member.case_no), member)
        except ValidationError as exc:
            return render(request, 'doctor/edit_family.html', {
                'member': member, 'form_data': request.POST, 'case_no_error': exc.message,
            })

        name     = request.POST.get('name', '').strip()
        phone    = (request.POST.get('phone') or '').strip()
        if phone.lower() == 'none':
            phone = ''
        relation = request.POST.get('relation', '').strip()
        gender   = request.POST.get('gender', '')
        dob      = request.POST.get('dob')
        bld_grop = request.POST.get('bld_grop')
        # Validate required fields
        if not name:
            messages.error(request, 'Name is required.')
            return render(request, 'doctor/edit_family.html', {
                'member': member,
                'form_data': request.POST,
            })

        # Check for duplicate phone (exclude self)
        if phone and FamilyMember.objects.filter(phone=phone).exclude(pk=member.pk).exists():
            messages.error(request, 'This phone number is already registered.')
            return render(request, 'doctor/edit_family.html', {
                'member': member,
                'form_data': request.POST,
            })

        # Update member
        member.name     = name
        member.phone    = phone if phone else None
        member.relation = relation
        member.gender   = gender if gender else None
        member.dob      = dob if dob else None
        member.bld_grop = bld_grop if bld_grop else None

        member.case_no = case_no
        member.save()

        return redirect('doctor:manage_patients')

    return render(request, 'doctor/edit_family.html', {'member': member})

@never_cache
@role_required('doctor')
def delete_family(request, hid):
    from . import hashid as _hashid
    try:
        member_id = _hashid.decode_hash(hid)
    except Exception:
        return get_object_or_404(FamilyMember, id=0)

    member = get_object_or_404(FamilyMember, id=member_id)

    if request.method == 'POST':
        member.delete()
    return redirect('doctor:manage_patients')

from .models import DoctorLeave
from clinic.models import ClinicSettings

def _leave_appointments(doctor, dates, leave_type, lunch_start):
    appointments = Appointment.objects.filter(
        doctor=doctor,
        appointment_date__in=dates,
        status__in=['pending', 'confirmed'],
        is_archived=False,
    ).select_related('patient__user', 'family_member').order_by('appointment_date', 'time_slot')

    if leave_type != 'full_day' and not lunch_start:
        appointments = appointments.none()
    elif leave_type == 'first_half':
        appointments = appointments.filter(time_slot__lt=lunch_start)
    elif leave_type == 'second_half':
        appointments = appointments.filter(time_slot__gte=lunch_start)

    return appointments


def _leave_ranges(records):
    groups = []
    for leave in records:
        previous = groups[-1] if groups else None
        if (previous and previous['end'] + timedelta(days=1) == leave.date
                and previous['leave'].leave_type == leave.leave_type
                and previous['leave'].reason == leave.reason):
            previous['end'] = leave.date
            previous['ids'].append(leave.pk)
        else:
            groups.append({'leave': leave, 'end': leave.date, 'ids': [leave.pk]})
    for group in groups:
        start, end = group['leave'].date, group['end']
        label = end.strftime('%d %b %Y').lstrip('0')
        if start != end:
            fmt = '%d %b %Y' if start.year != end.year else '%d %b' if start.month != end.month else '%d'
            label = start.strftime(fmt).lstrip('0') + '–' + label
        group['label'] = label
    return groups


@login_required(login_url='doctor:login')
@role_required('doctor')
def leave_appointment_preview(request):
    if request.method != 'GET':
        return JsonResponse({'error': 'Invalid method.'}, status=405)

    try:
        start_date = date.fromisoformat(request.GET.get('from_date', ''))
        end_date = date.fromisoformat(request.GET.get('to_date', ''))
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Please choose a valid date range.'}, status=400)

    day_count = (end_date - start_date).days + 1
    if start_date < timezone.localdate():
        return JsonResponse({'error': 'Leave cannot be added for a past date.'}, status=400)
    if day_count < 1 or day_count > 60:
        return JsonResponse({'error': 'Please choose a valid range of up to 60 days.'}, status=400)

    leave_type = request.GET.get('leave_type')
    if leave_type not in dict(DoctorLeave.LEAVE_CHOICES):
        return JsonResponse({'error': 'Please select a leave type.'}, status=400)

    doctor = get_default_doctor()
    existing_dates = DoctorLeave.objects.filter(
        doctor=doctor,
        date__range=(start_date, end_date),
    ).values_list('date', flat=True)
    dates_without_leave = [
        start_date + timedelta(days=offset)
        for offset in range(day_count)
        if start_date + timedelta(days=offset) not in existing_dates
    ]

    clinic = ClinicSettings.objects.first()
    appointments = _leave_appointments(doctor, dates_without_leave, leave_type, clinic and clinic.lunch_start)
    count = appointments.count()
    preview = []
    for appointment in appointments[:10]:
        patient_name = (
            appointment.family_member.name
            if appointment.family_member_id
            else appointment.patient.user.get_full_name() or appointment.patient.user.username
        )
        preview.append({
            'patient': patient_name,
            'date': appointment.appointment_date.strftime('%d %b %Y'),
            'time': appointment.time_slot.strftime('%I:%M %p').lstrip('0'),
        })

    return JsonResponse({
        'count': count,
        'appointments': preview,
        'more': max(count - len(preview), 0),
    })


@login_required(login_url='doctor:login')
@role_required('doctor')
def manage_leaves(request):
    doctor = get_default_doctor()
    today = timezone.localdate()
    leave_records = DoctorLeave.objects.filter(doctor=doctor)
    upcoming_leaves = leave_records.filter(date__gte=today).order_by('date')
    past_leaves = leave_records.filter(date__lt=today).order_by('date')

    if request.method == 'POST':
        start_date = request.POST.get('from_date')
        end_date = request.POST.get('to_date') or start_date
        leave_type = request.POST.get('leave_type')
        if leave_type not in dict(DoctorLeave.LEAVE_CHOICES):
            messages.error(request, 'Please select a leave type.')
            return redirect('doctor:manage_leaves')
        reason = request.POST.get('reason')

        try:
            start_date = date.fromisoformat(start_date)
            end_date = date.fromisoformat(end_date)
        except (TypeError, ValueError):
            messages.error(request, 'Please enter a valid leave date range.')
            return redirect('doctor:manage_leaves')

        day_count = (end_date - start_date).days + 1
        if start_date < timezone.localdate():
            messages.error(request, 'Leave cannot be added for a past date')
            return redirect('doctor:manage_leaves')
        if day_count < 1:
            messages.error(request, 'To date cannot be before From date.')
            return redirect('doctor:manage_leaves')
        if day_count > 60:
            messages.error(request, 'A leave range cannot exceed 60 days.')
            return redirect('doctor:manage_leaves')

        dates = [start_date + timedelta(days=offset) for offset in range(day_count)]
        added_dates = []
        cancelled_count = 0
        clinic = ClinicSettings.objects.first()

        for leave_date in dates:
            _, created = DoctorLeave.objects.get_or_create(
                doctor=doctor,
                date=leave_date,
                defaults={'leave_type': leave_type, 'reason': reason},
            )
            if not created:
                continue
            added_dates.append(leave_date)

        overlapping = _leave_appointments(doctor, added_dates, leave_type, clinic and clinic.lunch_start)
        for appointment in overlapping:
            appointment.status = 'cancelled'
            appointment.cancellation_reason = reason
            appointment.save(update_fields=['status', 'cancellation_reason'])
            appointment_email(appointment, 'appointment_cancelled')
            cancelled_count += 1

        if added_dates:
            if start_date == end_date:
                date_label = f'{start_date.day} {start_date.strftime("%b")}'
            elif start_date.year == end_date.year and start_date.month == end_date.month:
                date_label = f'{start_date.day}–{end_date.day} {end_date.strftime("%b")}'
            else:
                date_label = f'{start_date.day} {start_date.strftime("%b")}–{end_date.day} {end_date.strftime("%b")}'
                if start_date.year != end_date.year:
                    date_label = f'{start_date.day} {start_date.strftime("%b %Y")}–{end_date.day} {end_date.strftime("%b %Y")}'
            msg = f"Leave added for {len(added_dates)} {'day' if len(added_dates) == 1 else 'days'} ({date_label})."
            if len(added_dates) != day_count:
                msg += ' Existing leave dates were skipped.'
            if cancelled_count:
                msg += f' {cancelled_count} appointment(s) were automatically cancelled.'
            elif leave_type != 'full_day' and not (clinic and clinic.lunch_start):
                msg += ' Please set clinic lunch time in settings for accurate half-day tracking.'
            messages.success(request, msg)
        else:
            messages.warning(request, 'Leave already exists for all selected dates.')
            
        return redirect('doctor:manage_leaves')

    return render(request, 'doctor/manage_leaves.html', {
        'upcoming_leaves': _leave_ranges(upcoming_leaves),
        'past_leaves': _leave_ranges(past_leaves)[::-1],
        'today': today,
    })


@login_required(login_url='doctor:login')
@role_required('doctor')
def delete_leave(request, pk):
    doctor = get_default_doctor()
    leave = get_object_or_404(DoctorLeave, pk=pk, doctor=doctor)
    if request.method == 'POST':
        if leave.date < timezone.localdate():
            messages.error(request, 'Past leaves cannot be cancelled.')
            return redirect('doctor:manage_leaves')
        ids = request.POST.getlist('leave_id') or [str(pk)]
        DoctorLeave.objects.filter(
            doctor=doctor, date__gte=leave.date, leave_type=leave.leave_type,
            reason=leave.reason, pk__in=[int(value) for value in ids if value.isdecimal()],
        ).delete()
        messages.success(request, 'Leave cancelled. Cancelled appointments were not restored.')
    return redirect('doctor:manage_leaves')

@never_cache
@role_required('doctor')
def old_data_upload(request):
    if request.method == 'POST':
        patient_id = request.POST.get('patient_id')
        family_member_id = request.POST.get('family_member_id')
        file = request.FILES.get('document')

        if not patient_id or not file:
            messages.error(request, 'Patient and document are required.')
            return redirect('doctor:old_data_upload')
        try:
            original_name = validate_uploaded_document(file)
        except ValidationError as e:
            messages.error(request, '; '.join(e.messages))
            return redirect('doctor:old_data_upload')

        try:
            if patient_id == 'family_only' and family_member_id:
                family_member = get_object_or_404(FamilyMember, id=family_member_id)
                patient = family_member.patient
            else:
                patient = get_object_or_404(Patient, id=patient_id)
                family_member = None
                
            PatientOldDocument.objects.create(
                patient=patient,
                family_member=family_member,
                file=file,
                original_name=original_name,
                uploaded_by=request.user
            )
            messages.success(request, 'Old data document uploaded successfully.')
            
            from . import hashid as _hashid
            if family_member:
                return redirect('doctor:view_patient', type='family', hid=_hashid.encode_id(family_member.id))
            else:
                return redirect('doctor:view_patient', type='main', hid=_hashid.encode_id(patient.id))
                
        except Exception as e:
            messages.error(request, f"Error uploading document: {str(e)}")
            return redirect('doctor:old_data_upload')
            
    recent_uploads = PatientOldDocument.objects.select_related(
        'patient__user', 'family_member'
    ).order_by('-uploaded_at')[:8]
    return render(request, 'doctor/old_data.html', {
        'recent_uploads': recent_uploads,
        'max_document_upload_size': MAX_DOCUMENT_UPLOAD_SIZE,
    })

@require_POST
@login_required(login_url='login')
def delete_old_document(request, hid):
    try:
        from doctor import hashid as _hashid
        doc_id = _hashid.decode_hash(hid)
        document = PatientOldDocument.objects.get(id=doc_id)
        
        # Only allow deleting if they are doctor or it belongs to them
        if hasattr(request.user, 'innermember') and request.user.innermember.role == 'doctor':
            document.delete()
            return JsonResponse({'success': True})
        else:
            return JsonResponse({'success': False, 'error': 'Unauthorized'}, status=403)
            
    except PatientOldDocument.DoesNotExist:
        return JsonResponse({'success': False, 'error': 'Document not found'}, status=404)
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=400)


# ─────────────────────────────────────────
# Patient Feedback
# ─────────────────────────────────────────

from accounts.models import PatientFeedback

@never_cache
@role_required('doctor')
def feedback_list(request):
    feedbacks = PatientFeedback.objects.only(
        'id',
        'name',
        'email',
        'phone',
        'rating',
        'message',
        'is_read',
        'created_at',
    )

    stats = feedbacks.aggregate(
        total_count=Count('id'),
        unread_count=Count('id', filter=Q(is_read=False)),
        avg_rating=Avg('rating'),
    )
    unread_ids = list(
        feedbacks.filter(is_read=False).values_list('id', flat=True)
    )

    if unread_ids:
        PatientFeedback.objects.filter(id__in=unread_ids).update(is_read=True)

    paginator = Paginator(feedbacks, 10)
    page_obj = paginator.get_page(request.GET.get('page'))

    page_range = [
        {
            'label': page_number,
            'number': page_number if isinstance(page_number, int) else None,
            'is_current': page_number == page_obj.number,
            'is_ellipsis': page_number == paginator.ELLIPSIS,
        }
        for page_number in paginator.get_elided_page_range(
            number=page_obj.number,
            on_each_side=1,
            on_ends=1,
        )
    ]

    return render(request, 'doctor/feedback.html', {
        'feedbacks': page_obj,
        'page_obj': page_obj,
        'page_range': page_range,
        'total_count': stats['total_count'],
        'unread_count': stats['unread_count'],
        'avg_rating': stats['avg_rating'],
        'unread_ids': unread_ids,
    })


@never_cache
@require_POST
@role_required('doctor')
def delete_feedback(request, pk):
    try:
        feedback = get_object_or_404(PatientFeedback, pk=pk)
        feedback.delete()
        return JsonResponse({'success': True})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=400)

@never_cache
@require_POST
@role_required('doctor')
def bulk_delete_feedback(request):
    try:
        data = json.loads(request.body)
        feedback_ids = data.get('feedback_ids', [])
        if not feedback_ids:
            return JsonResponse({'success': False, 'error': 'No feedback selected.'})
            
        feedbacks = PatientFeedback.objects.filter(id__in=feedback_ids)
        actual_count = feedbacks.count()
        feedbacks.delete()
        
        return JsonResponse({'success': True, 'message': f'{actual_count} feedback(s) deleted successfully.'})
    except Exception as e:
        logger.error(f"Error in bulk delete feedback: {e}")
        return JsonResponse({'success': False, 'error': 'An error occurred during deletion.'})

@never_cache
@role_required(('doctor', 'biller'))
def my_profile(request):
    from django.contrib.auth import update_session_auth_hash
    from .forms import StaffProfileForm

    member = request.user.innermember
    updating = 'update_profile' in request.POST
    form = StaffProfileForm(member, request.POST if updating else None, request.FILES if updating else None)
    password_error = ''
    if 'remove_profile_picture' in request.POST:
        old_picture = member.profile_picture
        member.profile_picture = None
        member.save(update_fields=['profile_picture'])
        if old_picture:
            transaction.on_commit(lambda: old_picture.delete(save=False), robust=True)
        messages.success(request, 'Profile picture removed successfully.')
        return redirect('doctor:my_profile')

    if updating and form.is_valid():
        data = form.cleaned_data
        old_picture = member.profile_picture
        with transaction.atomic():
            fields = ['first_name', 'last_name', 'username', 'email']
            for field in fields:
                setattr(request.user, field, data[field])
            request.user.save(update_fields=fields)
            member.phone = data['phone']
            if data['profile_picture']:
                member.profile_picture = data['profile_picture']
            member.save(update_fields=['phone', 'profile_picture'] if data['profile_picture'] else ['phone'])
            if old_picture and old_picture.name != member.profile_picture.name:
                transaction.on_commit(lambda: old_picture.delete(save=False), robust=True)
        messages.success(request, 'Profile updated successfully.')
        return redirect('doctor:my_profile')

    if 'change_password' in request.POST:
        new_password = request.POST.get('new_password', '')
        if not request.user.check_password(request.POST.get('current_password', '')):
            password_error = 'Incorrect current password.'
        elif new_password != request.POST.get('confirm_password', ''):
            password_error = 'New passwords do not match.'
        elif len(new_password) < 6:
            password_error = 'Password must be at least 6 characters.'
        else:
            request.user.set_password(new_password)
            request.user.save(update_fields=['password'])
            update_session_auth_hash(request, request.user)
            messages.success(request, 'Password changed successfully.')
            return redirect('doctor:my_profile')

    return render(request, 'doctor/my_profile.html', {
        'member': member, 'form': form, 'password_error': password_error,
        'password_fields': (
            ('current_password', 'Current password'),
            ('new_password', 'New password'),
            ('confirm_password', 'Confirm new password'),
        ),
    })


@never_cache
def register_view(request):
    # Only redirect if they are actually a logged-in doctor/staff
    if request.user.is_authenticated:
        try:
            if request.user.innermember:
                return redirect('doctor:dashboard')
        except:
            pass

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip().lower()
        phone = request.POST.get('phone', '').strip()
        password = request.POST.get('password', '')
        confirm_password = request.POST.get('confirm_password', '')

        if not all([name, username, email, phone, password, confirm_password]):
            return render(request, 'doctor/register.html', {'error': 'All fields are required.'})
        
        if password != confirm_password:
            return render(request, 'doctor/register.html', {'error': 'Passwords do not match.'})
            
        if not phone.isdigit() or len(phone) != 10:
            return render(request, 'doctor/register.html', {'error': 'Phone must be exactly 10 digits.'})
            
        if User.objects.filter(username=username).exists():
            return render(request, 'doctor/register.html', {'error': 'Username already exists.'})
            
        if User.objects.filter(email__iexact=email).exists():
            return render(request, 'doctor/register.html', {'error': 'Email already in use.'})
            
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError
        try:
            validate_password(password)
        except ValidationError as e:
            return render(request, 'doctor/register.html', {'error': ' '.join(e.messages)})

        name_parts = name.split(' ', 1)
        first_name = name_parts[0]
        last_name = name_parts[1] if len(name_parts) > 1 else ''

        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=username,
                    password=password,
                    email=email,
                    first_name=first_name,
                    last_name=last_name,
                    is_active=False
                )
                
                # Find owner doctor if exists
                owner = InnerMember.objects.filter(role='doctor', is_owner=True).first()
                owner_user = owner.user if owner else None
                
                InnerMember.objects.create(
                    user=user,
                    role='doctor',
                    is_owner=False,
                    phone=phone,
                    doctor=owner_user
                )
                
            messages.success(request, 'Registration submitted. You can log in after the clinic owner approves your account.')
            return redirect('doctor:login')
        except Exception as e:
            return render(request, 'doctor/register.html', {'error': 'Registration failed. Please try again.'})

    return render(request, 'doctor/register.html')

@require_POST
@role_required('doctor')
def approve_doctor(request, member_id):
    if not hasattr(request.user, 'innermember') or not request.user.innermember.is_owner:
        return JsonResponse({'success': False, 'error': 'Permission denied.'}, status=403)
        
    try:
        member = InnerMember.objects.get(id=member_id)
        if not member.user.is_active:
            member.user.is_active = True
            member.user.save()
            staff_invite(member.user)
        return JsonResponse({'success': True})
    except InnerMember.DoesNotExist:
        return JsonResponse({'success': False, 'error': 'Member not found.'})

@require_POST
@role_required('doctor')
def reject_doctor(request, member_id):
    if not hasattr(request.user, 'innermember') or not request.user.innermember.is_owner:
        return JsonResponse({'success': False, 'error': 'Permission denied.'}, status=403)
        
    try:
        member = InnerMember.objects.get(id=member_id)
        member.user.delete()
        return JsonResponse({'success': True})
    except InnerMember.DoesNotExist:
        return JsonResponse({'success': False, 'error': 'Member not found.'})


@never_cache
@login_required
@owner_required
def import_patients(request):
    """
    3-step patient import:
    1. GET: upload form
    2. POST file: parse & validate without writing to DB, show preview & summary
    3. POST confirm: create records for 'New' rows, re-checking duplicates at save time
    """
    import csv
    from django.http import HttpResponse
    from .forms import PatientImportForm
    from accounts.services.patient_import import (
        parse_import_file,
        validate_patient_rows,
        create_patients_from_rows,
    )

    step = "upload"
    summary = None
    preview_rows = None

    if request.method == "POST":
        action = request.POST.get("action", "")

        if action == "upload":
            form = PatientImportForm(request.POST, request.FILES)
            if form.is_valid():
                uploaded_file = form.cleaned_data["file"]
                try:
                    raw_rows = parse_import_file(uploaded_file)
                    if not raw_rows:
                        messages.error(request, "The uploaded file contains no data rows.")
                        return redirect("doctor:import_patients")

                    validated_rows = validate_patient_rows(raw_rows)

                    new_count = sum(1 for r in validated_rows if r["status"] == "New")
                    dup_count = sum(1 for r in validated_rows if r["status"] == "Duplicate")
                    err_count = sum(1 for r in validated_rows if r["status"] == "Error")

                    summary = {
                        "total": len(validated_rows),
                        "new": new_count,
                        "duplicate": dup_count,
                        "error": err_count,
                    }

                    # Store parsed rows in session for confirmation
                    request.session["patient_import_rows"] = validated_rows
                    request.session["patient_import_summary"] = summary
                    preview_rows = validated_rows
                    step = "preview"

                except Exception as e:
                    logger.exception("Failed to parse patient import file: %s", e)
                    messages.error(request, f"Failed to process file: {str(e)}")
                    return redirect("doctor:import_patients")
            else:
                step = "upload"

        elif action == "confirm":
            parsed_rows = request.session.get("patient_import_rows")
            if not parsed_rows:
                messages.error(request, "No import session found. Please upload the file again.")
                return redirect("doctor:import_patients")

            results = create_patients_from_rows(parsed_rows, dry_run=False)

            # Store skipped rows in session for download
            request.session["patient_import_skipped"] = results["skipped_rows"]
            # Clear parsed rows from session
            request.session.pop("patient_import_rows", None)
            request.session.pop("patient_import_summary", None)

            summary = {
                "total": results["total"],
                "created": results["created_count"],
                "duplicate": results["duplicate_count"],
                "error": results["error_count"],
                "skipped_count": len(results["skipped_rows"]),
            }
            step = "done"

        elif action == "cancel":
            request.session.pop("patient_import_rows", None)
            request.session.pop("patient_import_summary", None)
            messages.info(request, "Import cancelled.")
            return redirect("doctor:import_patients")

    else:
        form = PatientImportForm()
        # Clean up any leftover unconfirmed import rows on fresh GET
        request.session.pop("patient_import_rows", None)
        request.session.pop("patient_import_summary", None)

    return render(request, "doctor/import_patients.html", {
        "form": form if step == "upload" else None,
        "step": step,
        "summary": summary,
        "preview_rows": preview_rows,
    })


@never_cache
@login_required
@owner_required
def import_patients_sample(request):
    """
    Downloads sample CSV for patient import.
    """
    from django.http import HttpResponse
    from accounts.services.patient_import import generate_sample_csv

    csv_data = generate_sample_csv()
    response = HttpResponse(csv_data, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="patient_import_sample.csv"'
    return response


@never_cache
@login_required
@owner_required
def import_patients_skipped(request):
    """
    Downloads CSV of skipped rows (duplicates, errors) from the last import.
    """
    import csv
    import io
    from django.http import HttpResponse

    skipped_rows = request.session.get("patient_import_skipped", [])
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["row_num", "name", "phone", "email", "gender", "dob", "blood_group", "address", "status", "reason"])

    for r in skipped_rows:
        writer.writerow([
            r.get("row_num", ""),
            r.get("name", ""),
            r.get("phone", ""),
            r.get("email", ""),
            r.get("gender", ""),
            r.get("dob", ""),
            r.get("blood_group", ""),
            r.get("address", ""),
            r.get("status", ""),
            r.get("reason", ""),
        ])

    response = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="skipped_patients.csv"'
    return response


def _is_staff_user(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    return user.is_superuser or InnerMember.objects.filter(user=user).exists()


@login_required
def help_drawer(request):
    if not _is_staff_user(request.user):
        return JsonResponse({'error': 'Forbidden'}, status=403)
    view_name = request.GET.get('view_name', '').strip()
    url_name = request.GET.get('url_name', '').strip()
    topics = [
        topic
        for topic in HelpTopic.for_user(request.user)
        if topic.matches_url(view_name, url_name)
    ]
    help_language = _help_language(request)
    for topic in topics:
        _apply_help_translation(topic, help_language)
    return render(
        request,
        'doctor/partials/help_drawer_body.html',
        {'topics': topics, 'help_language': help_language, 'help_language_choices': [('hinglish', 'Hinglish'), ('hi', 'हिंदी'), ('gu', 'ગુજરાતી'), ('en', 'English')], 'help_lang_missing': any(getattr(t, '_help_lang_missing', False) for t in topics), 'drawer_request': True},
    )


@login_required
def help_center(request):
    if not _is_staff_user(request.user):
        return redirect('doctor:login')
    q = request.GET.get('q', '').strip()
    topics_qs = HelpTopic.for_user(request.user)
    if q:
        topics_qs = topics_qs.filter(
            Q(title__icontains=q)
            | Q(summary__icontains=q)
            | Q(body__icontains=q)
            | Q(key__icontains=q)
        )
    topics = list(topics_qs)
    help_language = _help_language(request)
    for topic in topics:
        _apply_help_translation(topic, help_language)
    area_labels = dict(HelpTopic.AREA_CHOICES)
    grouped_areas = []
    for area_key, area_label in HelpTopic.AREA_CHOICES:
        area_topics = [t for t in topics if t.area == area_key]
        if area_topics:
            grouped_areas.append({
                'key': area_key,
                'label': area_labels[area_key],
                'topics': area_topics,
            })
    return render(
        request,
        'doctor/help_center.html',
        {
            'grouped_areas': grouped_areas,
            'query': q,
            'total_topics': len(topics),
            'help_language': help_language,
            'help_language_choices': [('hinglish', 'Hinglish'), ('hi', 'हिंदी'), ('gu', 'ગુજરાતી'), ('en', 'English')],
            'help_lang_missing': any(getattr(t, '_help_lang_missing', False) for t in topics),
        },
    )


@login_required
def help_article(request, key):
    if not _is_staff_user(request.user):
        return redirect('doctor:login')
    topic = get_object_or_404(HelpTopic.for_user(request.user), key=key)
    help_language = _help_language(request)
    _apply_help_translation(topic, help_language)
    related_topics = (
        HelpTopic.for_user(request.user)
        .filter(area=topic.area)
        .exclude(pk=topic.pk)[:5]
    )
    return render(
        request,
        'doctor/help_article.html',
        {
            'topic': topic,
            'related_topics': related_topics,
            'help_language': help_language,
            'help_language_choices': [('hinglish', 'Hinglish'), ('hi', 'हिंदी'), ('gu', 'ગુજરાતી'), ('en', 'English')],
            'help_lang_missing': getattr(topic, '_help_lang_missing', False),
        },
    )


def _help_language(request):
    allowed = {'hinglish', 'hi', 'gu', 'en'}
    if request.method == 'POST' and request.POST.get('help_language') in allowed:
        language = request.POST['help_language']
        if request.user.is_authenticated:
            member = InnerMember.objects.filter(user=request.user).first()
            if member:
                member.help_language = language
                member.save(update_fields=['help_language'])
        request.session['help_language'] = language
        return language
    member = InnerMember.objects.filter(user=request.user).first() if request.user.is_authenticated else None
    if member and member.help_language != 'hinglish':
        return member.help_language
    requested = request.GET.get('help_language')
    if requested in allowed:
        request.session['help_language'] = requested
        return requested
    return member.help_language if member else request.session.get('help_language', 'hinglish')


def _apply_help_translation(topic, language):
    if language == 'hinglish':
        return
    translation = topic.translations.filter(lang=language).first()
    if not translation:
        topic._help_lang_missing = True
        return
    topic.title = translation.title
    topic.summary = translation.summary
    topic.body = translation.body



