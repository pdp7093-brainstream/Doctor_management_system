from datetime import date, time
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.models import Patient
from appointment.models import Appointment, Prescription, PrescriptionItem, Visit
from clinic.models import ClinicSettings
from doctor import hashid
from doctor.models import InnerMember
from medicine.models import Medicine, MedicineVariant
from therapy.models import (
    BILLING_TYPE_PACKAGE,
    BILLING_TYPE_PER_SESSION,
    PrescriptionTherapy,
    Therapy,
    TherapySession,
    TherapyBillItem,
)
from .models import Bill, BillItem, PaymentSettings
from .views import generate_bill_from_visit


class BillingFlowTests(TestCase):
    def setUp(self):
        ClinicSettings.objects.create(default_gst=Decimal('0'), default_consultation_fee=Decimal('0'))

        self.doctor_user = User.objects.create_user(username='doctor', password='password')
        self.doctor = InnerMember.objects.create(user=self.doctor_user, role='doctor', is_owner=True)
        patient_user = User.objects.create_user(username='patient', password='password')
        self.patient = Patient.objects.get(user=patient_user)
        self.patient.phone = '9876543210'
        self.patient.save(update_fields=['phone'])
        appointment = Appointment.objects.create(
            patient=self.patient,
            doctor=self.doctor,
            appointment_date=date(2026, 1, 2),
            time_slot=time(10, 0),
        )
        self.visit = Visit.objects.create(patient=self.patient, doctor=self.doctor, appointment=appointment)
        self.prescription = Prescription.objects.create(visit=self.visit)

    def test_front_desk_case_number_for_new_patient_only(self):
        biller = User.objects.create_user(username='manual-biller')
        InnerMember.objects.create(user=biller, role='biller')
        self.client.force_login(biller)
        self.patient.case_no = '1039'
        self.patient.save(update_fields=['case_no'])
        data = {
            'name': 'New Patient', 'email': 'new@example.org', 'phone': '9876543211',
            'appointment_date': '2026-01-03', 'appointment_time': '10:00', 'case_no': ' 1039 ',
        }
        url = reverse('billing:add_bill')
        self.assertContains(self.client.post(url, data), 'Case No. 1039 is already used by patient')
        self.assertFalse(User.objects.filter(email=data['email']).exists())
        self.client.post(url, {**data, 'case_no': ' 1040 '})
        patient = Patient.objects.get(phone=data['phone'])
        self.assertEqual(patient.case_no, '1040')
        self.client.post(url, {**data, 'patient_id': patient.pk, 'appointment_time': '11:00'})
        patient.refresh_from_db()
        self.assertEqual(patient.case_no, '1040')

    def add_medicine_item(self, short_name, name, price, dosage='1-2', days=3):
        medicine = Medicine.objects.create(name=name, short_name=short_name)
        variant = MedicineVariant.objects.create(
            medicine=medicine,
            power='10 mg',
            cost_price=Decimal('1.00'),
            selling_price=Decimal(price),
            pack_size=1, pack_unit='tab',
        )
        return PrescriptionItem.objects.create(
            prescription=self.prescription,
            medicine_variant=variant,
            dosage=dosage,
            dose_unit='tab',
            days=days,
        )

    def test_generates_bill_with_prescription_medicines_and_total(self):
        self.add_medicine_item('med1', 'Medicine One', '2.50', dosage='1-2', days=4)
        self.add_medicine_item('med2', 'Medicine Two', '1.25', dosage='1-0-1', days=2)

        bill = generate_bill_from_visit(self.visit)

        self.assertEqual(bill.items.count(), 2)
        self.assertEqual(bill.subtotal, Decimal('35.00'))
        self.assertEqual(bill.total, Decimal('35.00'))
        self.assertEqual(
            sum(item.total_price for item in bill.items.all()), Decimal('35.00')
        )

    def test_repeat_does_not_duplicate_items_and_new_item_creates_addon(self):
        first_item = self.add_medicine_item('med1', 'Medicine One', '2.00')
        original_bill = generate_bill_from_visit(self.visit)

        repeated_bill = generate_bill_from_visit(self.visit)
        self.assertEqual(repeated_bill, original_bill)
        self.assertEqual(BillItem.objects.filter(bill=original_bill).count(), 1)
        first_item.refresh_from_db()
        self.assertEqual(first_item.bill_id, original_bill.id)

        second_item = self.add_medicine_item('med2', 'Medicine Two', '3.00')
        addon_bill = generate_bill_from_visit(self.visit)

        self.assertTrue(addon_bill.is_addon)
        self.assertEqual(addon_bill.parent_bill, original_bill)
        self.assertEqual(addon_bill.items.count(), 1)
        self.assertEqual(addon_bill.items.get().medicine_variant, second_item.medicine_variant)
        self.assertEqual(BillItem.objects.count(), 2)

    def test_therapy_package_once_and_per_session_only_unbilled_done_sessions(self):
        package_therapy = Therapy.objects.create(name='Package Therapy')
        session_therapy = Therapy.objects.create(name='Session Therapy')
        package = PrescriptionTherapy.objects.create(
            prescription=self.prescription,
            therapy=package_therapy,
            billing_type=BILLING_TYPE_PACKAGE,
            total_sessions=5,
            package_price=Decimal('100.00'),
        )
        per_session = PrescriptionTherapy.objects.create(
            prescription=self.prescription,
            therapy=session_therapy,
            billing_type=BILLING_TYPE_PER_SESSION,
            total_sessions=4,
            session_price=Decimal('25.00'),
        )
        first_done = TherapySession.objects.create(prescription_therapy=per_session, session_no=1)
        TherapySession.objects.create(
            prescription_therapy=per_session,
            session_no=2,
            status=TherapySession.STATUS_MISSED,
        )

        first_bill = generate_bill_from_visit(self.visit)

        first_done.refresh_from_db()
        package_line = TherapyBillItem.objects.get(prescription_therapy=package)
        session_line = TherapyBillItem.objects.get(prescription_therapy=per_session)
        self.assertEqual(package_line.amount, Decimal('100.00'))
        self.assertEqual(package_line.sessions, 5)
        self.assertEqual(session_line.sessions, 1)
        self.assertEqual(session_line.amount, Decimal('25.00'))
        self.assertEqual(first_done.bill, first_bill)

        second_done = TherapySession.objects.create(prescription_therapy=per_session, session_no=3)
        addon_bill = generate_bill_from_visit(self.visit)

        self.assertTrue(addon_bill.is_addon)
        self.assertEqual(TherapyBillItem.objects.filter(prescription_therapy=package).count(), 1)
        self.assertEqual(TherapyBillItem.objects.filter(prescription_therapy=per_session).count(), 2)
        self.assertEqual(TherapyBillItem.objects.get(bill=addon_bill).sessions, 1)
        second_done.refresh_from_db()
        self.assertEqual(second_done.bill, addon_bill)
        self.assertEqual(
            list(TherapyBillItem.objects.filter(prescription_therapy=per_session).values_list('amount', flat=True)),
            [Decimal('25.00'), Decimal('25.00')],
        )

    def test_bill_detail_is_available_to_doctor_and_blocked_for_patient(self):
        self.add_medicine_item('med1', 'Medicine One', '2.00')
        url = reverse('billing:bill_detail', kwargs={'hid': hashid.encode_id(self.visit.id)})

        self.client.force_login(self.doctor_user)
        self.assertEqual(self.client.get(url).status_code, 200)

        self.client.force_login(self.patient.user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/dashboard/')
        self.assertNotIn('Medicine One', response.content.decode())

    def test_print_invoice_uses_bill_amounts_and_omits_clinical_text(self):
        self.visit.notes = self.visit.symptoms = 'PRIVATE_VISIT_TEXT'
        self.visit.save(update_fields=['notes', 'symptoms'])
        bill = Bill.objects.create(
            visit=self.visit, consultation_fee=Decimal('300'), subtotal=Decimal('120000'),
            discount=Decimal('100'), gst_percent=Decimal('5'), payment_method='upi',
            payment_status='unpaid', notes='PRIVATE_BILL_TEXT',
        )
        self.client.force_login(self.doctor_user)
        url = reverse('billing:print_bill', args=[hashid.encode_id(self.visit.id)])
        for status in ('unpaid', 'partial'):
            bill.payment_status = status
            bill.save()
            self.assertEqual(self.client.get(url).status_code, 403)
        bill.payment_status = 'paid'
        bill.save()
        page = self.client.get(url)
        for label in ['Consultation', 'In person', '₹1,20,300.00', '₹6,000.00', 'Payments: UPI · ₹1,26,200.00']:
            self.assertContains(page, label)
        self.assertNotContains(page, 'PRIVATE_')
        self.assertNotContains(page, 'Balance due')

    def test_printed_bill_does_not_show_diagnosis(self):
        self.visit.diagnosis = 'SECRET_CLINICAL_DIAGNOSIS'
        self.visit.save(update_fields=['diagnosis'])
        bill = generate_bill_from_visit(self.visit)
        bill.payment_status = 'paid'
        bill.payment_method = 'cash'
        bill.save()
        biller_user = User.objects.create_user(username='biller-print', password='password')
        InnerMember.objects.create(user=biller_user, role='biller')
        url = (
            reverse('billing:print_bill', kwargs={'hid': hashid.encode_id(self.visit.id)})
            + f'?bill_id={hashid.encode_id(bill.id)}'
        )

        for user in (self.doctor_user, biller_user):
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, 'SECRET_CLINICAL_DIAGNOSIS')
            self.assertNotContains(response, 'Diagnosis')

    def test_delete_bill_forbidden_for_biller_and_keeps_appointment_for_doctor(self):
        bill = generate_bill_from_visit(self.visit)
        appointment_id = self.visit.appointment_id
        biller_user = User.objects.create_user(username='biller-del', password='password')
        InnerMember.objects.create(user=biller_user, role='biller')
        url = reverse('billing:delete_bill', kwargs={'hid': hashid.encode_id(bill.id)})

        self.client.force_login(biller_user)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Bill.objects.filter(pk=bill.pk).exists())
        self.assertTrue(Appointment.objects.filter(pk=appointment_id).exists())

        self.client.force_login(self.doctor_user)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Bill.objects.filter(pk=bill.pk).exists())
        self.assertTrue(Appointment.objects.filter(pk=appointment_id).exists())

    def test_bulk_delete_bills_forbidden_for_biller_and_keeps_appointment_for_doctor(self):
        import json

        bill = generate_bill_from_visit(self.visit)
        appointment_id = self.visit.appointment_id
        biller_user = User.objects.create_user(username='biller-bulk-del', password='password')
        InnerMember.objects.create(user=biller_user, role='biller')
        url = reverse('billing:bulk_delete_bills')
        payload = json.dumps({'bill_ids': [hashid.encode_id(bill.id)]})

        self.client.force_login(biller_user)
        response = self.client.post(url, data=payload, content_type='application/json')
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Bill.objects.filter(pk=bill.pk).exists())
        self.assertTrue(Appointment.objects.filter(pk=appointment_id).exists())

        self.client.force_login(self.doctor_user)
        response = self.client.post(url, data=payload, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        self.assertFalse(Bill.objects.filter(pk=bill.pk).exists())
        self.assertTrue(Appointment.objects.filter(pk=appointment_id).exists())

    def test_separate_gst_and_pack_details_match_print(self):
        clinic = ClinicSettings.get()
        clinic.default_gst = Decimal('5')
        clinic.consultation_gst = Decimal('2.50')
        clinic.default_consultation_fee = Decimal('100.20')
        clinic.save()
        item = self.add_medicine_item('gst', 'Medicine', '10.10', dosage='1-0-0', days=1)
        variant = item.medicine_variant
        variant.power = '650mg'
        variant.pack_size = 10
        variant.save()
        PrescriptionTherapy.objects.create(
            prescription=self.prescription, therapy=Therapy.objects.create(name='Package'),
            billing_type=BILLING_TYPE_PACKAGE, total_sessions=2, package_price=Decimal('40'),
        )
        bill = generate_bill_from_visit(self.visit)
        self.assertEqual(bill.medicine_gst_amount, Decimal('0.51'))
        self.assertEqual(bill.consultation_gst_amount, Decimal('2.51'))
        self.assertEqual(bill.total, Decimal('153.32'))
        self.client.force_login(self.doctor_user)
        detail = reverse('billing:bill_detail', args=[hashid.encode_id(self.visit.pk)])
        payload = self.review(bill, discount='2.00')
        self.assertEqual(self.client.post(detail, {**payload, 'payment_method': 'cash'}).status_code, 200)
        bill.refresh_from_db()
        self.assertEqual(bill.net_subtotal + bill.gst_amount, bill.total)
        for url in (detail, reverse('billing:print_bill', args=[hashid.encode_id(self.visit.pk)])):
            page = self.client.get(url)
            for value in ('650mg', '10 tab', 'GST on medicines (5%)', 'GST on consultation (2.50%)',
                          '₹148.30', '₹0.51', '₹2.51', '₹151.32'):
                self.assertContains(page, value)
        variant.pack_size = None
        variant.save()
        self.assertEqual(bill.items.get().pack_label, '—')

    def test_payment_access_preview_validation_and_switches(self):
        from .payment_settings import upi_uri
        url = reverse('billing:payment_settings')
        user = User.objects.create_user(username='payment-biller')
        InnerMember.objects.create(user=user, role='biller')
        self.client.force_login(user)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {'preview': '1'}).status_code, 403)
        self.client.force_login(self.doctor_user)
        legacy = url
        url = reverse("panel_settings", query={"tab": "payment"})
        self.assertRedirects(self.client.get(legacy), url)
        self.assertContains(self.client.get(url), 'Accept Cash')
        settings = PaymentSettings.get()
        self.assertTrue(settings.accept_upi and settings.accept_cash)
        self.assertContains(self.client.post(url, {'upi_id': 'no-bank'}), 'Enter a valid UPI ID')
        data = {'upi_id': 'test@bank', 'payee_name': 'A & B', 'accept_upi': 'on'}
        self.assertEqual(upi_uri('test@bank', 'A & B'), 'upi://pay?pa=test%40bank&pn=A%20%26%20B&cu=INR')
        preview = self.client.post(url, {**data, 'preview': '1'})
        self.assertEqual(preview['Content-Type'], 'image/svg+xml')
        self.assertContains(preview, '<svg')
        self.assertFalse(PaymentSettings.get().upi_id)
        self.assertRedirects(self.client.post(url, data), url)
        self.assertEqual(PaymentSettings.objects.count(), 1)
        self.assertNotIn('cash', dict(PaymentSettings.get().methods()))
        detail = reverse('billing:bill_detail', args=[hashid.encode_id(self.visit.pk)])
        self.assertNotContains(self.client.get(detail), 'option value="cash"')
        self.client.post(detail, {'payment_method': 'cash', 'payment_status': 'paid'})
        self.assertEqual(self.visit.bills.get().payment_status, 'unpaid')
        self.client.force_login(User.objects.create_superuser('payment-admin'))
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(reverse('admin:billing_paymentsettings_change', args=[1])).status_code, 200)

    def review(self, bill, **changes):
        detail = reverse('billing:bill_detail', args=[hashid.encode_id(bill.visit_id)])
        bill_id = hashid.encode_id(bill.pk)
        result = self.client.post(detail, {'bill_id': bill_id, 'action': 'review', **changes})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['amount'], f'{bill.total - Decimal(changes.get("discount", 0)):.2f}')
        return {'action': 'collect', 'bill_id': bill_id, 'quote': result.json()['quote']}

    def test_cash_payment_is_final_and_private(self):
        biller = User.objects.create_user(username='cashier')
        InnerMember.objects.create(user=biller, role='biller')
        self.client.force_login(biller)
        self.visit.diagnosis = self.visit.notes = 'PRIVATE_CLINICAL'
        self.visit.save()
        self.prescription.pathya = 'PRIVATE_RX'
        self.prescription.save()
        bill = Bill.objects.create(visit=self.visit, consultation_fee=Decimal('100.50'), notes='PRIVATE_NOTE')
        args = [hashid.encode_id(self.visit.pk)]
        detail = reverse('billing:bill_detail', args=args)
        invoice = reverse('billing:print_bill', args=args)
        page = self.client.get(detail)
        self.assertContains(page, 'Collect Payment')
        for text in ('PRIVATE_', invoice, 'Generate Bill', 'name="payment_status"'):
            self.assertNotContains(page, text)
        dialog = reverse('appointment:appointment_detail_modal', args=[hashid.encode_id(self.visit.appointment_id)])
        self.assertNotContains(self.client.get(dialog), 'PRIVATE_')
        self.assertEqual(self.client.get(invoice).status_code, 403)
        self.assertNotContains(self.client.get(reverse('billing:bill_list')), invoice)
        payload = self.review(bill)
        payload['payment_method'] = 'cash'
        self.assertEqual(self.client.post(detail, {**payload, 'amount_received': '100'}).status_code, 400)
        bill.refresh_from_db()
        self.assertEqual(bill.payment_status, 'unpaid')
        response = self.client.post(detail, {**payload, 'amount_received': '200', 'total': '1.00'})
        bill.refresh_from_db()
        self.assertEqual(bill.payment_method, 'cash')
        self.assertEqual(bill.payment_status, 'paid')
        self.assertEqual(bill.total, Decimal('100.50'))
        self.assertEqual(bill.collected_by, biller)
        self.assertIsNotNone(bill.paid_at)
        self.assertEqual(bill.notes, 'PRIVATE_NOTE')
        paid_at = bill.paid_at
        page = self.client.get(response.json()['url'])
        self.assertContains(page, 'Paid · Cash')
        self.assertContains(page, 'Print Invoice')
        self.assertNotContains(page, 'Collect Payment')
        self.assertContains(self.client.get(invoice), 'Payments: Cash')
        self.assertEqual(self.client.post(detail, payload).status_code, 409)
        bill.refresh_from_db()
        self.assertEqual(bill.paid_at, paid_at)

    def test_upi_quote_contains_exact_total_and_reference(self):
        from unittest.mock import patch
        from urllib.parse import parse_qs, urlsplit
        import qrcode

        self.client.force_login(self.doctor_user)
        settings = PaymentSettings.get()
        settings.accept_cash = False
        settings.save()
        bill = Bill.objects.create(visit=self.visit, consultation_fee=Decimal('234.50'))
        args = [hashid.encode_id(self.visit.pk)]
        detail = reverse('billing:bill_detail', args=args)
        page = self.client.get(detail)
        self.assertNotContains(page, 'id="method-cash"')
        self.assertContains(page, 'Set UPI in Payment Settings')
        payload = self.review(bill)
        for method in ('cash', 'card', 'upi'):
            self.assertEqual(self.client.post(detail, {**payload, 'payment_method': method}).status_code, 400)
        settings.upi_id = 'clinic@bank'
        settings.payee_name = 'Clinic & Care'
        settings.save()
        with patch('billing.payment_settings.qrcode.make', wraps=qrcode.make) as make:
            payload = self.review(bill)
        uri = urlsplit(make.call_args.args[0])
        self.assertEqual((uri.scheme, uri.netloc), ('upi', 'pay'))
        self.assertEqual(parse_qs(uri.query), {
            'pa': ['clinic@bank'], 'pn': ['Clinic & Care'], 'am': ['234.50'],
            'cu': ['INR'], 'tn': [bill.bill_number],
        })
        payload.update(payment_method='upi', payment_ref='  ABC123  ')
        self.assertEqual(self.client.post(detail, payload).status_code, 200)
        self.assertEqual(self.client.post(detail, payload).status_code, 409)
        bill.refresh_from_db()
        self.assertEqual(bill.payment_ref, 'ABC123')
        self.assertEqual(bill.collected_by, self.doctor_user)
        invoice = self.client.get(reverse('billing:print_bill', args=args))
        self.assertContains(invoice, 'Payments: UPI')
        self.assertContains(invoice, 'ABC123')
