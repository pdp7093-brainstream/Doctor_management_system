import logging
from django.shortcuts import render, redirect, get_object_or_404
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.views import View
from django.contrib.auth.mixins import LoginRequiredMixin
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from decimal import Decimal

logger = logging.getLogger(__name__)
from .models import Bill, BillItem, PaymentSettings, gst_for
from .collection import review_payment, collect_payment
from appointment.models import Visit, Appointment, Prescription, PrescriptionItem
from django.contrib.auth.models import User
from notifications.emails import appointment_email
from accounts.models import Patient, FamilyMember
from accounts.services.case_numbers import validate_case_number
from doctor.models import InnerMember
from clinic.models import ClinicSettings
from doctor.mixins import BillingAccessMixin
from django.utils import timezone
from django.utils.dateparse import parse_date

def get_bill_summary(visit):
    """
    Summary of all bills for a visit - original + addon bills
    Returns payment tracking information
    """
    
    # Original bill
    original_bill = Bill.objects.filter(visit=visit, is_addon=False, is_archived=False).first()
    addon_bills = Bill.objects.filter(visit=visit, is_addon=True, is_archived=False)
    
    summary = {
        'original_bill': original_bill,
        'addon_bills': list(addon_bills),
        'original_total': original_bill.total if original_bill else Decimal('0'),
        'addon_total': sum(b.total for b in addon_bills),
        'grand_total': Decimal('0'),
        'original_paid': original_bill.total if (original_bill and original_bill.payment_status == 'paid') else Decimal('0'),
        'addon_paid': sum(b.total for b in addon_bills if b.payment_status == 'paid'),
        'total_paid': Decimal('0'),
        'pending_amount': Decimal('0'),
    }
    
    summary['grand_total'] = summary['original_total'] + summary['addon_total']
    summary['total_paid'] = summary['original_paid'] + summary['addon_paid']
    summary['pending_amount'] = summary['grand_total'] - summary['total_paid']
    
    return summary

def generate_bill_from_visit(visit):
    """
    Automatically generate bill when visit is completed.
    Creates BillItems from unbilled Prescription items.
    Will also create Addon bills if new medicines are added after the first bill.

    The entire operation is wrapped in transaction.atomic() so that any
    failure during BillItem creation rolls back the whole bill, preventing
    partial/incomplete bills.
    """
    from django.utils import timezone
    from therapy.materials import create_therapy_line
    from therapy.models import (
        BILLING_TYPE_PACKAGE,
        BILLING_TYPE_PER_SESSION,
        TherapySession,
    )

    prescription = getattr(visit, 'prescription', None)

    if not prescription:
        return None

    # All items that haven't been billed yet
    new_items = list(
        prescription.items.select_related(
            'medicine_variant__medicine'
        ).filter(billed_on__isnull=True)
    )

    pending_therapy_rows = []
    for prescribed in prescription.therapies.select_related('therapy').exclude(status='cancelled'):
        if prescribed.billing_type == BILLING_TYPE_PACKAGE:
            if not prescribed.package_billed_id and not prescribed.therapy_bill_items.filter(billing_type=BILLING_TYPE_PACKAGE).exists():
                package_amount = prescribed.package_price or Decimal('0')
                pending_therapy_rows.append({
                    'prescribed': prescribed,
                    'billing_type': BILLING_TYPE_PACKAGE,
                    'sessions': prescribed.total_sessions,
                    'unit_price': package_amount,
                    'amount': package_amount,
                })
        elif prescribed.billing_type == BILLING_TYPE_PER_SESSION:
            if prescribed.session_records.filter(
                status=TherapySession.STATUS_DONE,
                bill__isnull=True,
            ).exists():
                pending_therapy_rows.append({
                    'prescribed': prescribed,
                    'billing_type': BILLING_TYPE_PER_SESSION,
                })

    # Check if a bill already exists
    existing_bill = Bill.objects.filter(visit=visit, is_addon=False, is_archived=False).first()

    clinic = ClinicSettings.get()

    # Determine consultation fee based on appointment consultation_type if available
    consultation_fee = clinic.default_consultation_fee
    appt = getattr(visit, 'appointment', None)
    appt_type = getattr(appt, 'consultation_type', None)
    if appt_type == 'phone':
        consultation_fee = getattr(clinic, 'phone_consultation_fee', clinic.default_consultation_fee)
    elif appt_type == 'video':
        consultation_fee = getattr(clinic, 'video_consultation_fee', clinic.default_consultation_fee)

    if not new_items and not pending_therapy_rows:
        if not existing_bill:
            # No prescription items — create a consultation-only bill
            with transaction.atomic():
                bill = Bill.objects.create(
                    visit=visit,
                    subtotal=0,
                    gst_percent=clinic.default_gst,
                    consultation_gst_percent=clinic.consultation_gst,
                    consultation_fee=consultation_fee,
                    is_addon=False,
                )
            return bill
        else:
            return visit.bills.filter(is_archived=False).order_by('-created_at').first()

    try:
        with transaction.atomic():
            if existing_bill:
                # Create Addon bill — no consultation fee on amendments
                bill = Bill.objects.create(
                    visit=visit,
                    subtotal=0,
                    gst_percent=clinic.default_gst,
                    consultation_gst_percent=clinic.consultation_gst,
                    consultation_fee=0,
                    is_addon=True,
                    parent_bill=existing_bill,
                    notes="Prescription amendment/addon",
                )
            else:
                # Create original bill
                bill = Bill.objects.create(
                    visit=visit,
                    subtotal=0,
                    gst_percent=clinic.default_gst,
                    consultation_gst_percent=clinic.consultation_gst,
                    consultation_fee=consultation_fee,
                    is_addon=False,
                )

            subtotal = Decimal('0')

            for item in new_items:
                variant = item.medicine_variant

                if not variant and hasattr(item, 'mix'):
                    mix = item.mix
                    BillItem.objects.create(
                        bill=bill, medicine_name=mix.name, power=mix.weight,
                        quantity=1, unit_price=mix.price, total_price=mix.price,
                    )
                    subtotal += mix.price
                    item.billed_on, item.bill_id = timezone.now(), bill.id
                    item.save(update_fields=['billed_on', 'bill_id', 'updated_at'])
                    continue
                if not variant:
                    logger.warning(
                        "PrescriptionItem id=%s has no medicine_variant — skipping.",
                        item.pk,
                    )
                    continue

                qty = item.quantity
                if not qty:
                    raise ValueError(f'Enter a pack quantity for {variant.medicine.name} before billing.')
                unit_price = variant.selling_price
                total = qty * unit_price

                BillItem.objects.create(
                    bill=bill,
                    medicine_variant=variant,
                    medicine_name=variant.medicine.name,
                    power=variant.power,
                    quantity=qty,
                    unit_price=unit_price,
                    total_price=total,
                )

                subtotal += total

                # Mark the item as billed
                item.billed_on = timezone.now()
                item.bill_id = bill.id
                item.save(update_fields=['billed_on', 'bill_id', 'updated_at'])

            for therapy_row in pending_therapy_rows:
                prescribed = therapy_row['prescribed']
                if therapy_row['billing_type'] == BILLING_TYPE_PACKAGE:
                    if prescribed.package_billed_id or prescribed.therapy_bill_items.filter(billing_type=BILLING_TYPE_PACKAGE).exists():
                        continue
                    therapy_line = create_therapy_line(
                        bill=bill,
                        prescription_therapy=prescribed,
                        therapy_name=prescribed.therapy.name,
                        billing_type=BILLING_TYPE_PACKAGE,
                        sessions=prescribed.total_sessions,
                        unit_price=therapy_row['unit_price'],
                        amount=therapy_row['amount'],
                    )
                    prescribed.package_billed = bill
                    prescribed.save(update_fields=['package_billed'])
                    subtotal += therapy_line.amount
                else:
                    unbilled_sessions = list(
                        prescribed.session_records.select_for_update().filter(
                            status=TherapySession.STATUS_DONE,
                            bill__isnull=True,
                        )
                    )
                    if not unbilled_sessions:
                        continue
                    session_price = prescribed.session_price or Decimal('0')
                    amount = len(unbilled_sessions) * session_price
                    therapy_line = create_therapy_line(
                        bill=bill,
                        prescription_therapy=prescribed,
                        therapy_name=prescribed.therapy.name,
                        billing_type=BILLING_TYPE_PER_SESSION,
                        sessions=len(unbilled_sessions),
                        unit_price=session_price,
                        amount=amount,
                    )
                    for therapy_session in unbilled_sessions:
                        therapy_session.bill = bill
                        therapy_session.save(update_fields=['bill'])
                    subtotal += therapy_line.amount

            bill.subtotal = subtotal
            bill.save()

    except Exception as exc:
        logger.error(
            "generate_bill_from_visit failed for visit id=%s: %s",
            visit.pk, exc, exc_info=True,
        )
        raise

    return bill

@method_decorator(never_cache, name='dispatch')
class BillDetailView(LoginRequiredMixin,BillingAccessMixin, View):
    login_url = 'doctor:login'

    def get(self, request, hid):
        from appointment.views import resolve_hid
        vid = resolve_hid(hid)
        if vid is None:
            return get_object_or_404(Visit, id=0)

        visit = get_object_or_404(Visit, id=vid)

        # Generate bill (so that any pending items will be billed)
        latest_bill = generate_bill_from_visit(visit)

        bill_id = request.GET.get('bill_id')
        if bill_id:
            # bill_id may be a hashid or numeric id
            from appointment.views import resolve_hid
            bid = resolve_hid(bill_id)

            if bid is None:
                bill = None
            else:
                bill = get_object_or_404(Bill, id=bid, visit=visit, is_archived=False)
        else:
            bill = latest_bill

        if not bill:
            # If no bill exists, check for original bill
            bill = Bill.objects.filter(visit=visit, is_addon=False, is_archived=False).first()
            if not bill:
                messages.error(request, 'No prescription found for this visit!')
                return redirect('appointment:manage_appointments')

        # Bill summary - with all bills
        bill_summary = get_bill_summary(visit)
        therapy_items = list(bill.therapy_items.all())
        therapy_subtotal = sum((item.amount for item in therapy_items), Decimal('0'))
        medicine_subtotal = bill.subtotal - therapy_subtotal
        return render(request, 'billing/bill_detail.html', {
            'bill': bill,
            'visit': visit,
            'bill_summary': bill_summary,
            'payment_methods': PaymentSettings.get().methods() if bill.payment_status == 'unpaid' else [],
            'medicine_items': bill.items.select_related('medicine_variant__medicine__medicine_type'),
            'legacy_tax': bill.medicine_gst_amount != gst_for(medicine_subtotal, bill.gst_percent),
            'medicine_subtotal': medicine_subtotal,
            'therapy_subtotal': therapy_subtotal,
            'therapy_bill_items': therapy_items,
        })

    @transaction.atomic
    def post(self, request, hid):
        from appointment.views import resolve_hid
        bill = get_object_or_404(
            Bill.objects.select_for_update(),
            pk=resolve_hid(request.POST.get('bill_id')),
            visit_id=resolve_hid(hid),
            is_archived=False,
        )
        if bill.payment_status != 'unpaid':
            return JsonResponse({'error': 'This bill is no longer unpaid.'}, status=409)
        settings = PaymentSettings.get()
        try:
            if request.POST.get('action') == 'review':
                return review_payment(request, bill, settings)
            if request.POST.get('action') == 'collect':
                return collect_payment(request, bill, settings)
        except ValidationError as exc:
            return JsonResponse({'error': exc.messages[0]}, status=400)
        return JsonResponse({'error': 'Invalid payment action.'}, status=400)


@method_decorator(never_cache, name='dispatch')
class BillListView(LoginRequiredMixin, BillingAccessMixin, View):
    login_url = 'doctor:login'

    def get(self, request, *, case_no_error=None):
        
        search         = request.GET.get('search', '')
        bill_date      = request.GET.get('bill_date', '')
        selected_month = request.GET.get('bill_month', '')
        payment_status = request.GET.get('payment_status', 'all')

        bills = Bill.objects.select_related(
            'visit__patient__user'
        ).filter(is_archived=False).order_by('-created_at')

        # Global stats (not affected by search/filters)
        now = timezone.now()
        all_bills = Bill.objects.filter(is_archived=False)
        total_bills_count = all_bills.count()
        this_month_count = all_bills.filter(created_at__year=now.year, created_at__month=now.month).count()
        total_unpaid = all_bills.filter(payment_status='unpaid').count()
        total_partial = all_bills.filter(payment_status='partial').count()
        bill_months = all_bills.dates('bill_date', 'month', order='DESC')

        # Search — patient name ya bill number
        if search:
            from django.db.models import Q
            bills = bills.filter(
                Q(bill_number__icontains=search) |
                Q(visit__appointment__family_member__name__icontains=search) |
                Q(visit__patient__user__first_name__icontains=search) |
                Q(visit__patient__user__last_name__icontains=search) |
                Q(visit__patient__user__username__icontains=search) |
                Q(visit__patient__phone__icontains=search)
            )

        # Date filter
        if bill_date:
            bills = bills.filter(bill_date=bill_date)

        # Month filter
        if selected_month:
            month_date = parse_date(f'{selected_month}-01')
            if month_date:
                bills = bills.filter(
                    bill_date__year=month_date.year,
                    bill_date__month=month_date.month
                )

        # Status filter
        if payment_status and payment_status != 'all':
            bills = bills.filter(payment_status=payment_status)

        # Month-wise pagination logic
        from django.core.paginator import Paginator
        from django.db.models import Sum

        filtered_months = bills.dates('bill_date', 'month', order='DESC')
        
        month_paginator = Paginator(filtered_months, 4)
        month_page_number = request.GET.get('page', 1)
        month_page_obj = month_paginator.get_page(month_page_number)

        month_data = []
        for m_date in month_page_obj:
            month_bills = bills.filter(
                bill_date__year=m_date.year, 
                bill_date__month=m_date.month
            ).order_by('-created_at')

            totals = month_bills.aggregate(
                total_sum=Sum('total'),
            )
            total_sum = totals.get('total_sum') or 0
            
            paid_sum = month_bills.filter(payment_status='paid').aggregate(t=Sum('total'))['t'] or 0
            unpaid_sum = month_bills.filter(payment_status='unpaid').aggregate(t=Sum('total'))['t'] or 0

            page_param_name = f"page_{m_date.strftime('%Y_%m')}"
            inner_page_number = request.GET.get(page_param_name, 1)
            inner_paginator = Paginator(month_bills, 5)
            inner_page_obj = inner_paginator.get_page(inner_page_number)

            month_data.append({
                'month_date': m_date,
                'month_name': m_date.strftime('%B %Y'),
                'total_amount': total_sum,
                'paid_amount': paid_sum,
                'unpaid_amount': unpaid_sum,
                'bills': inner_page_obj,
                'page_param': page_param_name,
            })

        context_data = {
            'case_no_error': case_no_error,
            'new_patient': request.POST if case_no_error else {},
            'month_data':     month_data,
            'page_obj':       month_page_obj,
            'search':         search,
            'bill_date':      bill_date,
            'selected_month': selected_month,
            'bill_months':    bill_months,
            'payment_status': payment_status,
            'total_bills_count': total_bills_count,
            'this_month_count': this_month_count,
            'total_unpaid': total_unpaid,
            'total_partial': total_partial,
        }

        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return render(request, 'billing/bill_list.html', context_data)

        doctors = InnerMember.objects.filter(role='doctor').select_related('user')
        context_data['doctors'] = doctors

        return render(request, 'billing/bill_list.html', context_data)


@method_decorator(never_cache, name='dispatch')
class AddBillView(LoginRequiredMixin, BillingAccessMixin, View):
    login_url = 'doctor:login'

    @transaction.atomic
    def post(self, request):
        name = (request.POST.get('name') or '').strip()
        phone = (request.POST.get('phone') or '').strip()
        email = (request.POST.get('email') or '').strip().lower()
        appointment_date = request.POST.get('appointment_date')
        appointment_time = request.POST.get('appointment_time')
        patient_id = request.POST.get('patient_id')
        family_member_id = request.POST.get('family_member_id')

        if not name or not phone or not appointment_date or not appointment_time:
            messages.error(request, 'Name, phone, appointment date and time are required.')
            return redirect('billing:bill_list')

        # Resolve selected patient / family member (if chosen from suggestions)
        patient = None
        family_member = None
        if family_member_id:
            try:
                family_member = FamilyMember.objects.get(id=family_member_id)
                patient = family_member.patient
            except FamilyMember.DoesNotExist:
                family_member = None

        if not patient and patient_id:
            try:
                patient = Patient.objects.get(id=patient_id)
            except Patient.DoesNotExist:
                patient = None

        # If still no patient found, fallback to lookup by phone or create new
        if not patient:
            patient = Patient.objects.filter(phone=phone).first()

        if not patient:
            if not email:
                messages.error(request, 'Email is required.')
                return redirect('billing:bill_list')

            try:
                validate_email(email)
            except ValidationError:
                messages.error(request, 'Enter a valid email address.')
                return redirect('billing:bill_list')

            if User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists():
                messages.error(request, 'Email already in use.')
                return redirect('billing:bill_list')

            try:
                case_no = validate_case_number(request.POST.get('case_no'))
            except ValidationError as exc:
                return BillListView().get(request, case_no_error=exc.message)

            # create new User
            parts = name.split()
            first_name = parts[0] if parts else ''
            last_name = ' '.join(parts[1:]) if len(parts) > 1 else ''

            user = User.objects.create_user(username=email, email=email, first_name=first_name, last_name=last_name)
            user.set_unusable_password()
            user.save()
            try:
                patient = user.patient
                patient.case_no = case_no
                patient.phone = phone
                patient.save()
            except Patient.DoesNotExist:
                try:
                    patient = Patient.objects.create(user=user, phone=phone, case_no=case_no)
                except Exception:
                    logger.exception('Failed to create patient for new billing user')
                    messages.error(request, 'Could not save the patient. Please try again.')
                    return redirect('billing:bill_list')

        # parse appointment date/time
        appt_date_val = timezone.localdate()
        appt_time_val = timezone.localtime().time()
        try:
            appt_date_val = timezone.datetime.strptime(appointment_date, '%Y-%m-%d').date()
            appt_time_val = timezone.datetime.strptime(appointment_time, '%H:%M').time()
        except Exception:
            pass

        # create appointment and visit
        consultation_type = request.POST.get('consultation_type', 'in_person')
        from doctor.utils import get_default_doctor
        doctor = get_default_doctor()
        appointment = Appointment.objects.create(
            patient=patient,
            doctor=doctor,
            appointment_date=appt_date_val,
            time_slot=appt_time_val,
            status='pending',
            consultation_type=consultation_type,
            family_member=family_member
        )
        appointment_email(appointment, "booking_requested")

        visit = Visit.objects.create(
            patient=patient,
            doctor=doctor,
            appointment=appointment,
            visted_status='in_progress'
        )

        # redirect to prescription page to allow doctor to add prescription and then generate bill
        from django.urls import reverse
        from doctor import hashid as _hashid
        return redirect(reverse('appointment:prescription', args=[_hashid.encode_id(visit.id)]))

@method_decorator(never_cache, name='dispatch')
class DeleteBillView(LoginRequiredMixin, BillingAccessMixin, View):
    login_url = 'doctor:login'
    
    def post(self, request, hid):
        if not InnerMember.objects.filter(user=request.user, role='doctor').exists():
            return HttpResponseForbidden('Only doctors can delete bills.')

        # Accept numeric id or hashid for bill
        from appointment.views import resolve_hid
        bid = resolve_hid(hid)

        bill = get_object_or_404(Bill, id=bid, is_archived=False)
        bill_number = bill.bill_number

        bill.delete()

        messages.success(request, f'Bill {bill_number} deleted successfully.')
        return redirect('billing:bill_list')

@method_decorator(never_cache, name='dispatch')
class PrintBillView(LoginRequiredMixin,BillingAccessMixin,View):
    login_url = 'doctor:login'

    def get(self, request, hid):
        # Fetch Visit + Bill. Accept numeric or hashid for visit and bill_id.
        from appointment.views import resolve_hid
        vid = resolve_hid(hid)
        if vid is None:
            return get_object_or_404(Visit, id=0)

        visit = get_object_or_404(Visit, id=vid)
        bill_id = request.GET.get('bill_id')
        if bill_id:
            from appointment.views import resolve_hid
            bid = resolve_hid(bill_id)

            if bid is None:
                bill = None
            else:
                bill = get_object_or_404(Bill, id=bid, visit=visit, is_archived=False)
        else:
            bill = Bill.objects.filter(visit=visit, is_addon=False, is_archived=False).first()

        if bill is None:
            raise Http404("Bill not found")

        if bill.payment_status != 'paid':
            return HttpResponseForbidden('Payment is required before printing.')

        from doctor.utils import get_default_doctor
        from therapy.models import BILLING_TYPE_PACKAGE

        clinic = ClinicSettings.get()
        appointment = visit.appointment
        family = appointment.family_member if appointment else None
        patient = family or visit.patient
        doctor = visit.doctor or (appointment.doctor if appointment else None)
        consultant = doctor.user.get_full_name() if doctor else ''
        consultant = consultant or clinic.doctor_name
        if not consultant:
            doctor = doctor or get_default_doctor()
            consultant = (doctor.user.get_full_name() or doctor.user.username) if doctor else '—'

        rows = []
        if bill.consultation_fee > 0:
            mode = appointment.get_consultation_type_display() if appointment else 'In person'
            rows.append(('Consultation', mode.capitalize(), bill.consultation_fee, 1, bill.consultation_fee))
        for item in bill.items.select_related('medicine_variant__medicine__medicine_type').order_by('pk'):
            variant = item.medicine_variant
            kind = variant.medicine.medicine_type if variant else None
            detail = ' · '.join(filter(None, [kind.name if kind else '', f'Pack: {item.pack_label}']))
            rows.append((f'{item.medicine_name} {item.power}'.strip(), detail, item.unit_price, item.quantity, item.total_price))
        therapy_total = Decimal('0')
        for item in bill.therapy_items.order_by('pk'):
            therapy_total += item.amount
            package = item.billing_type == BILLING_TYPE_PACKAGE
            detail = f'Therapy package · {item.sessions} sessions' if package else 'Therapy session'
            rows.append((item.therapy_name, detail, item.unit_price, 1 if package else item.sessions, item.session_amount))
            for material in item.material_lines:
                amount = Decimal(material['amount'])
                rows.append(('Material: ' + material['label'], '', amount, 1, amount))

        # Partial bills store a status only. Neither payment amount can be inferred.
        paid = {'paid': bill.total, 'unpaid': Decimal('0')}.get(bill.payment_status)
        return render(request, 'billing/bill_print.html', {
            'bill': bill,
            'patient_name': family.name if family else patient.user.get_full_name(),
            'phone': patient.phone or visit.patient.phone,
            'case_no': (family or patient).case_no,
            'consultant': consultant,
            'registration': clinic.registration_no,
            'rows': rows,
            'legacy_tax': bill.medicine_gst_amount != gst_for(bill.subtotal - therapy_total, bill.gst_percent),
            'subtotal': bill.net_subtotal,
            'paid': paid,
            'balance': bill.total - paid if paid is not None else None,
        })

@method_decorator(never_cache, name='dispatch')
class BulkDeleteBillView(LoginRequiredMixin, BillingAccessMixin, View):
    login_url = 'doctor:login'
    
    def post(self, request):
        import json

        if not InnerMember.objects.filter(user=request.user, role='doctor').exists():
            return JsonResponse({'success': False, 'error': 'Only doctors can delete bills.'}, status=403)

        try:
            data = json.loads(request.body)
            bill_ids = data.get('bill_ids', [])
            
            if not bill_ids:
                return JsonResponse({'success': False, 'error': 'No bills selected.'})
            
            decoded_ids = []
            for hid in bill_ids:
                from appointment.views import resolve_hid
                bid = resolve_hid(hid)
                if bid:
                    decoded_ids.append(bid)
            
            if not decoded_ids:
                return JsonResponse({'success': False, 'error': 'Invalid bill IDs.'})
            
            bills = Bill.objects.filter(id__in=decoded_ids, is_archived=False)
            actual_count = bills.count()
            bills.delete()

            return JsonResponse({'success': True, 'message': f'{actual_count} bill(s) deleted successfully.'})
            
        except Exception as e:
            logger.error(f"Error in bulk delete bills: {e}")
            return JsonResponse({'success': False, 'error': 'An error occurred during deletion.'})
