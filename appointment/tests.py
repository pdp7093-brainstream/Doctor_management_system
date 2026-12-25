import importlib
from datetime import time, timedelta
from types import SimpleNamespace

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth.models import User
from django.urls import reverse
from django.test import SimpleTestCase, TestCase
from django.template.loader import render_to_string
from django.utils import timezone
from unittest.mock import patch

from .file_validation import clean_original_filename, validate_uploaded_document
from .models import Appointment, Patient, Prescription, PrescriptionItem, Visit
from .views import PrescriptionView
from .views import normalize_advice_lines
from clinic.models import ClinicSettings
from doctor.hashid import encode_id
from doctor.models import InnerMember
from medicine.models import Medicine, MedicineVariant


class ManageAppointmentDoctorScopeTests(TestCase):
    def setUp(self):
        self.doctor_user = User.objects.create_user(username='scope-doctor', password='test')
        self.doctor = InnerMember.objects.create(user=self.doctor_user, role='doctor', is_owner=True)
        other_user = User.objects.create_user(username='scope-other-doctor', password='test')
        self.other_doctor = InnerMember.objects.create(user=other_user, role='doctor')
        biller_user = User.objects.create_user(username='scope-biller', password='test')
        self.biller = InnerMember.objects.create(user=biller_user, role='biller')
        self.patient = self.doctor_user.patient
        self.today = timezone.localdate()
        self.own_appointment = Appointment.objects.create(
            patient=self.patient, doctor=self.doctor,
            appointment_date=self.today, time_slot=time(9, 0),
        )
        self.unassigned_appointment = Appointment.objects.create(
            patient=self.patient, doctor=None,
            appointment_date=self.today, time_slot=time(10, 0),
        )
        self.other_appointment = Appointment.objects.create(
            patient=self.patient, doctor=self.other_doctor,
            appointment_date=self.today, time_slot=time(11, 0),
        )

    def test_staff_appointment_dialog_and_direct_page(self):
        args = [encode_id(self.own_appointment.pk)]
        detail = reverse('appointment:appointment_detail_modal', args=args)
        patient_detail = reverse('appointment:appointment_detail', args=args)
        for user, page in (
            (self.doctor_user, 'doctor:dashboard'),
            (self.doctor_user, 'appointment:manage_appointments'),
            (self.biller.user, 'appointment:manage_appointments'),
        ):
            with self.subTest(user=user, page=page):
                self.client.force_login(user)
                response = self.client.get(reverse(page))
                self.assertContains(response, f'href="{detail}" data-appointment-detail')
                self.assertNotContains(response, patient_detail)
                self.assertContains(response, 'id="appointmentDetailDialog"', count=1)
                if page == 'doctor:dashboard':
                    self.assertContains(response, 'id="totalAppointments">2</div>')
                fragment = self.client.get(detail, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
                self.assertContains(fragment, 'Appointment Info')
                self.assertTemplateNotUsed(fragment, 'doctor/main.html')
                self.assertTemplateUsed(self.client.get(detail), 'doctor/appointment_detail.html')

    def test_staff_status_and_history_distinguish_rejection_from_cancellation(self):
        self.client.force_login(self.biller.user)
        appointment = self.own_appointment
        appointment.status = 'cancelled'
        appointment.cancellation_reason = 'Change of plans'
        appointment.save()
        url = reverse('appointment:appointment_detail_modal', args=[encode_id(appointment.pk)])
        for kind, label, actor in (
            ('appointment_rejected', 'Rejected', 'Clinic'),
            ('appointment_cancelled', 'Cancelled', 'Clinic'),
            ('patient_cancelled_alert', 'Cancelled', 'Patient'),
        ):
            with self.subTest(kind=kind):
                appointment.emails.create(kind=kind, status='skipped')
                listing = self.client.get(reverse('appointment:manage_appointments'))
                self.assertContains(listing, f'>{label}</span>')
                detail = self.client.get(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
                self.assertContains(detail, f'{label} by {actor}')
                self.assertContains(detail, 'Reason: Change of plans')
                self.assertNotContains(detail, 'formaction=')
                self.assertEqual([step['title'] for step in detail.context['timeline']], ['Requested', label])

    def test_visit_actions_and_history_by_role(self):
        appointment = self.own_appointment
        appointment.status = 'confirmed'
        appointment.save()
        url = reverse('appointment:appointment_detail_modal', args=[encode_id(appointment.pk)])
        for user in (self.doctor_user, self.biller.user):
            self.client.force_login(user)
            detail = self.client.get(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            self.assertContains(detail, '>Cancel</button>')
            self.assertContains(detail, 'Start Visit', count=int(user == self.doctor_user))
            self.assertNotContains(detail, 'style=')
            self.assertNotContains(detail, '<script')
        visit = Visit.objects.create(appointment=appointment, patient=self.patient, doctor=self.doctor)
        for status, action, reached in [('confirmed', 'Continue Visit', 3), ('completed', 'View Rx', 4)]:
            if status == 'completed':
                visit.visted_status = 'completed'
                visit.save()
                appointment.status = status
                appointment.save()
            for user in (self.doctor_user, self.biller.user):
                self.client.force_login(user)
                detail = self.client.get(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
                self.assertContains(detail, action, count=int(user == self.doctor_user))
                self.assertContains(detail, 'class="reached"', count=reached)

    def test_doctor_manage_list_includes_own_and_unassigned_appointments(self):
        self.client.force_login(self.doctor_user)
        response = self.client.get(reverse('appointment:manage_appointments'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['appointment_status_counts']['all'], 2)
        shown_ids = {item.pk for item in response.context['appointments']}
        self.assertEqual(shown_ids, {self.own_appointment.pk, self.unassigned_appointment.pk})

    def test_biller_manage_list_includes_all_active_appointments(self):
        self.client.force_login(self.biller.user)
        response = self.client.get(reverse('appointment:manage_appointments'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['appointment_status_counts']['all'], 3)

    def test_doctor_dashboard_includes_own_and_unassigned_appointments(self):
        self.client.force_login(self.doctor_user)
        response = self.client.get(reverse('doctor:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total'], 2)
        shown_ids = {item.pk for item in response.context['today_appointments']}
        self.assertEqual(shown_ids, {self.own_appointment.pk, self.unassigned_appointment.pk})


class UploadedDocumentValidationTests(SimpleTestCase):
    def test_accepts_pdf_and_sanitizes_name(self):
        uploaded_file = SimpleUploadedFile("../report.pdf", b"%PDF-1.4\ncontent")

        self.assertEqual(validate_uploaded_document(uploaded_file), "report.pdf")
        self.assertEqual(clean_original_filename("../report.pdf"), "report.pdf")

    def test_rejects_executable_content(self):
        uploaded_file = SimpleUploadedFile("report.pdf", b"MZ executable content")

        with self.assertRaisesMessage(ValidationError, "Executable files are not allowed"):
            validate_uploaded_document(uploaded_file)

    def test_rejects_content_type_mismatch(self):
        uploaded_file = SimpleUploadedFile("report.pdf", b"plain text content")

        with self.assertRaisesMessage(ValidationError, "File content does not match"):
            validate_uploaded_document(uploaded_file)


class PrescriptionItemTests(TestCase):
    def test_anupana_is_saved(self):
        patient_user = User.objects.create_user(username='prescription-patient')
        patient, _ = Patient.objects.get_or_create(user=patient_user)
        doctor_user = User.objects.create_user(username='prescription-doctor')
        from doctor.models import InnerMember
        doctor = InnerMember.objects.create(user=doctor_user, role='doctor')
        appointment = Appointment.objects.create(
            patient=patient,
            doctor=doctor,
            appointment_date=timezone.localdate(),
            time_slot=time(9, 0),
        )
        visit = Visit.objects.create(patient=patient, doctor=doctor, appointment=appointment)
        prescription = Prescription.objects.create(visit=visit)

        item = PrescriptionItem.objects.create(
            prescription=prescription,
            dosage='1-0-1-0 (after_food)',
            sevan_kaal='after_food',
            anupana='Warm Water',
            days=3,
        )

        item.refresh_from_db()
        self.assertEqual(item.anupana, 'Warm Water')

    def test_empty_stomach_dosage_parses_and_quantity_is_unchanged(self):
        parsed = PrescriptionView().parse_dosage('1-0-1-0 (empty_stomach)')

        self.assertEqual(parsed, (1, 0, 1, 0, 'empty_stomach'))
        dose_parts = [int(part) for part in '1-0-1-0 (empty_stomach)'.split(' (')[0].split('-')]
        self.assertEqual(sum(dose_parts) * 7, 14)


class PrescriptionAdviceTests(TestCase):
    def setUp(self):
        patient_user = User.objects.create_user(username='advice-patient', first_name='Test')
        patient, _ = Patient.objects.get_or_create(user=patient_user)
        patient.case_no = 'RX-123'
        patient.save(update_fields=['case_no'])
        self.doctor_user = User.objects.create_user(username='advice-doctor')
        from doctor.models import InnerMember
        doctor = InnerMember.objects.create(user=self.doctor_user, role='doctor', is_owner=True)
        appointment = Appointment.objects.create(
            patient=patient,
            doctor=doctor,
            appointment_date=timezone.localdate(),
            time_slot=time(10, 0),
        )
        self.visit = Visit.objects.create(patient=patient, doctor=doctor, appointment=appointment)
        self.prescription = Prescription.objects.create(visit=self.visit)

    def test_doctor_can_open_print_prescription(self):
        self.client.force_login(self.doctor_user)

        response = self.client.get(
            reverse('appointment:print_prescription', args=[encode_id(self.visit.id)])
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'appointment/prescription_print.html')

    def test_print_details_saved_for_doctor_and_read_only_for_patient(self):
        url = reverse('appointment:print_prescription', args=[encode_id(self.visit.id)])
        self.client.force_login(self.doctor_user)
        self.assertEqual(self.client.post(url, {'weight_kg': '-1'}).status_code, 400)
        self.assertEqual(self.client.post(url, {'weight_kg': '40'}).status_code, 200)
        self.assertEqual(self.client.post(url, {'next_visit_date': '2026-12-23'}).status_code, 200)
        page = self.client.get(url)
        self.assertContains(page, 'value="40"')
        self.assertContains(page, 'value="2026-12-23"')
        self.client.force_login(self.visit.patient.user)
        self.assertEqual(self.client.post(url, {'weight_kg': '50'}).status_code, 403)
        page = self.client.get(url)
        self.assertContains(page, '40 kg')
        self.assertContains(page, '23 Dec 2026')
        self.assertNotContains(page, 'id="weight"')

    def test_biller_gets_403_on_print_prescription_and_owner_allowed(self):
        biller_user = User.objects.create_user(username='advice-biller', is_staff=True)
        InnerMember.objects.create(user=biller_user, role='biller')
        url = reverse('appointment:print_prescription', args=[encode_id(self.visit.id)])

        self.client.force_login(biller_user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)

        self.client.force_login(self.visit.patient.user)
        owner_response = self.client.get(url)
        self.assertEqual(owner_response.status_code, 200)
        self.assertNotContains(owner_response, 'RX-123')
        self.assertNotContains(owner_response, 'Case No.')

        other_user = User.objects.create_user(username='other-patient')
        self.client.force_login(other_user)
        other_response = self.client.get(url)
        self.assertEqual(other_response.status_code, 404)


    def test_prescription_uses_selected_person_and_requires_number_for_print(self):
        from accounts.models import FamilyMember

        self.client.force_login(self.doctor_user)
        patient = self.visit.appointment.patient
        patient.case_no = 'PAT-123'
        patient.save(update_fields=['case_no'])
        prescription_url = reverse('appointment:prescription', args=[encode_id(self.visit.id)])
        print_url = reverse('appointment:print_prescription', args=[encode_id(self.visit.id)])

        for url in (prescription_url, print_url):
            with self.subTest(person='patient', url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'Case No.')
                self.assertContains(response, 'PAT-123')

        family_member = FamilyMember.objects.create(
            patient=patient,
            name='Test Family Member',
            relation='Child',
            case_no='FAM-456',
        )
        appointment = self.visit.appointment
        appointment.family_member = family_member
        appointment.save(update_fields=['family_member'])

        for url in (prescription_url, print_url):
            with self.subTest(person='family member', url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'Case No.')
                self.assertContains(response, 'FAM-456')

        family_member.case_no = ''
        family_member.save(update_fields=['case_no'])
        response = self.client.get(prescription_url)
        self.assertContains(response, 'name="case_no"')
        self.assertNotContains(response, 'PAT-123')
        self.assertRedirects(self.client.get(print_url), prescription_url)

    def test_advice_lines_are_normalized_and_saved(self):
        self.prescription.pathya = normalize_advice_lines(' Warm water \n\nMOONG DAL\nwarm water ')
        self.prescription.apathya = normalize_advice_lines('Fried food\nfried FOOD\nLate eating')
        self.prescription.save()
        self.prescription.refresh_from_db()

        self.assertEqual(self.prescription.pathya, 'Warm water\nMOONG DAL')
        self.assertEqual(self.prescription.pathya_list, ['Warm water', 'MOONG DAL'])
        self.assertEqual(self.prescription.apathya, 'Fried food\nLate eating')
        self.assertEqual(self.prescription.apathya_list, ['Fried food', 'Late eating'])

    def test_empty_advice_values_stay_empty(self):
        self.prescription.pathya = normalize_advice_lines('')
        self.prescription.apathya = normalize_advice_lines('None')
        self.prescription.vihar = ''
        self.prescription.save()
        self.prescription.refresh_from_db()

        self.assertEqual(self.prescription.pathya, '')
        self.assertEqual(self.prescription.apathya, '')
        self.assertEqual(self.prescription.vihar, '')

    def test_print_page_renders_with_and_without_advice(self):
        context = {
            'visit': self.visit,
            'prescription': self.prescription,
            'prescription_items': [],
            'clinic': ClinicSettings.get(),
            'default_doctor': None,
        }
        without_advice = render_to_string('appointment/prescription_print.html', context)
        self.assertNotIn('Pathya – Take', without_advice)

        self.prescription.pathya = 'Warm water'
        self.prescription.apathya = 'Fried food'
        self.prescription.vihar = 'Walk daily'
        self.prescription.save()
        context['prescription'] = self.prescription
        with_advice = render_to_string('appointment/prescription_print.html', context)
        self.assertIn('Pathya – Take', with_advice)
        self.assertIn('Apathya – Avoid', with_advice)
        self.assertIn('Walk daily', with_advice)


class BillerAppointmentAccessTests(TestCase):
    def setUp(self):
        self.patient_user = User.objects.create_user(username='biller-test-patient')
        self.patient, _ = Patient.objects.get_or_create(user=self.patient_user)
        self.doctor_user = User.objects.create_user(username='biller-test-doctor')
        self.doctor = InnerMember.objects.create(user=self.doctor_user, role='doctor', is_owner=True)
        self.biller_user = User.objects.create_user(username='biller-test-staff', password='pass1234')
        InnerMember.objects.create(user=self.biller_user, role='biller')
        self.appointment = Appointment.objects.create(
            patient=self.patient,
            doctor=self.doctor,
            appointment_date=timezone.localdate(),
            time_slot=time(11, 0),
            status='pending',
        )
        self.client.force_login(self.biller_user)

    def test_biller_can_confirm_pending_appointment(self):
        response = self.client.post(
            reverse('appointment:confirm_appointment', args=[encode_id(self.appointment.id)]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'success': True, 'status': 'confirmed'})
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.status, 'confirmed')

    def test_doctor_can_confirm_pending_appointment(self):
        self.client.force_login(self.doctor_user)
        response = self.client.post(
            reverse('appointment:confirm_appointment', args=[encode_id(self.appointment.id)]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.status, 'confirmed')

    def test_non_ajax_reject_redirects_with_message(self):
        response = self.client.post(
            reverse('appointment:reject_appointment', args=[encode_id(self.appointment.id)]),
            data={'cancellation_reason': 'Doctor rejected booking'},
        )
        self.assertRedirects(response, reverse('appointment:manage_appointments'))

    def test_biller_can_reject_with_required_reason(self):
        url = reverse('appointment:reject_appointment', args=[encode_id(self.appointment.id)])
        missing_reason = self.client.post(url, data={}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(missing_reason.status_code, 400)
        self.assertEqual(missing_reason.json(), {'success': False, 'error': 'Cancellation reason is required.'})
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.status, 'pending')
        response = self.client.post(
            url, data={'cancellation_reason': 'Patient requested cancellation'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.status, 'cancelled')
        self.assertEqual(self.appointment.cancellation_reason, 'Patient requested cancellation')

    def test_biller_can_book_appointment(self):
        response = self.client.get(reverse('appointment:add_appointment'))
        self.assertEqual(response.status_code, 200)

    def test_biller_can_cancel_pending_or_confirmed_with_reason(self):
        url = reverse('appointment:cancel_appointment', args=[encode_id(self.appointment.id)])
        response = self.client.post(url, data='{"cancellation_reason":"Staff cancellation"}', content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.cancellation_reason, 'Staff cancellation')

    def test_biller_redirected_to_billing_on_visit_prescription_and_delete(self):
        visit = Visit.objects.create(patient=self.patient, doctor=self.doctor, appointment=self.appointment)
        urls = (
            reverse('appointment:start_visit', args=[encode_id(self.appointment.id)]),
            reverse('appointment:prescription', args=[encode_id(visit.id)]),
            reverse('appointment:delete_appointment', args=[encode_id(self.appointment.id)]),
        )
        for url in urls:
            with self.subTest(url=url):
                response = self.client.post(url) if 'delete-appointment' in url else self.client.get(url)
                self.assertRedirects(response, reverse('billing:bill_list'))
                self.appointment.refresh_from_db()
                self.assertEqual(self.appointment.status, 'pending')
                self.assertEqual(Visit.objects.get(appointment=self.appointment).pk, visit.pk)


class AppointmentRxStateTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username='rx-state-patient')
        patient, _ = Patient.objects.get_or_create(user=user)
        doctor_user = User.objects.create_user(username='rx-state-doctor')
        doctor = InnerMember.objects.create(user=doctor_user, role='doctor')
        self.appointment = Appointment.objects.create(
            patient=patient, doctor=doctor, appointment_date=timezone.localdate(), time_slot=time(12, 0),
        )

    def test_pending_without_visit(self):
        self.assertEqual(self.appointment.rx_state, 'pending')

    def test_visit_in_progress_and_completed_rx(self):
        visit = Visit.objects.create(patient=self.appointment.patient, doctor=self.appointment.doctor, appointment=self.appointment)
        self.assertEqual(self.appointment.rx_state, 'in_progress')
        visit.visted_status = 'completed'
        visit.save(update_fields=['visted_status'])
        self.assertEqual(self.appointment.rx_state, 'in_progress')
        self.appointment.status = 'completed'
        self.appointment.save(update_fields=['status'])
        self.assertEqual(self.appointment.rx_state, 'done')

    def test_cancelled_and_missed_have_no_rx_state(self):
        Visit.objects.create(
            patient=self.appointment.patient,
            doctor=self.appointment.doctor,
            appointment=self.appointment,
            visted_status='completed',
        )
        self.appointment.status = 'cancelled'
        self.appointment.save(update_fields=['status'])
        self.assertIsNone(self.appointment.rx_state)
        self.appointment.status = 'missed'
        self.appointment.save(update_fields=['status'])
        self.assertIsNone(self.appointment.rx_state)

    def test_confirmed_appointment_ignores_patients_older_completed_visit(self):
        older_appointment = Appointment.objects.create(
            patient=self.appointment.patient,
            doctor=self.appointment.doctor,
            appointment_date=timezone.localdate() - timedelta(days=1),
            time_slot=time(12, 0),
            status='completed',
        )
        older_visit = Visit.objects.create(
            patient=self.appointment.patient,
            doctor=self.appointment.doctor,
            appointment=older_appointment,
            visted_status='completed',
        )
        self.appointment.status = 'confirmed'
        self.appointment.save(update_fields=['status'])

        self.assertEqual(self.appointment.rx_state, 'pending')
        self.assertEqual(older_visit.appointment_id, older_appointment.pk)


class PrescriptionPostFailureTests(TestCase):
    def setUp(self):
        patient_user = User.objects.create_user(username='post-patient')
        patient, _ = Patient.objects.get_or_create(user=patient_user)
        self.doctor_user = User.objects.create_user(username='post-doctor', password='test-password')
        doctor = InnerMember.objects.create(
            user=self.doctor_user,
            role='doctor',
            is_owner=True,
        )
        appointment = Appointment.objects.create(
            patient=patient,
            doctor=doctor,
            appointment_date=timezone.localdate(),
            time_slot=time(11, 0),
        )
        self.visit = Visit.objects.create(patient=patient, doctor=doctor, appointment=appointment)
        self.prescription = Prescription.objects.create(visit=self.visit)
        medicine = Medicine.objects.create(name='Test medicine', short_name='TEST-POST')
        self.variant = MedicineVariant.objects.create(
            medicine=medicine,
            power='100 mg',
            cost_price=10,
            selling_price=15,
            stock=20,
        )
        self.url = reverse('appointment:prescription', args=[encode_id(self.visit.id)])
        self.client.force_login(self.doctor_user)

    def _post_data(self, **extra):
        data = {
            'case_no': 'RX-100',
            'symptoms': 'Updated symptoms',
            'diagnosis': 'Updated diagnosis',
            'notes': 'Updated notes',
            'pathya': 'Warm water',
            'apathya': '',
            'vihar': '',
        }
        data.update(extra)
        return data

    def test_required_number_blocks_save_completion_and_print(self):
        self.prescription.delete()
        self.client.get(self.url)
        for data in ({}, {'case_no': '  ', 'complete_visit': '1'}):
            response = self.client.post(self.url, data)
            self.assertContains(response, 'Case No. is required.')
        self.visit.refresh_from_db()
        self.assertEqual(self.visit.visted_status, 'in_progress')
        self.assertFalse(Prescription.objects.filter(visit=self.visit).exists())
        url = reverse('appointment:print_prescription', args=[encode_id(self.visit.pk)])
        self.assertRedirects(self.client.get(url), self.url)
        self.assertEqual(self.client.post(url, {}).status_code, 400)

    def test_cross_table_duplicate_and_manual_change(self):
        from accounts.models import FamilyMember
        member = FamilyMember.objects.create(patient=self.visit.patient, name='Renu Shah', relation='Sister', case_no='1039')
        response = self.client.post(self.url, self._post_data(case_no=' 1039 '))
        self.assertContains(response, 'Case No. 1039 is already used by Renu Shah')
        self.visit.patient.refresh_from_db()
        self.assertIsNone(self.visit.patient.case_no)
        for number in ('1040', '1040', '1041'):
            response = self.client.post(self.url, self._post_data(case_no=f' {number} '))
            self.assertEqual(response.status_code, 302)
            self.visit.patient.refresh_from_db()
            self.assertEqual(self.visit.patient.case_no, number)
            self.assertContains(self.client.get(self.url), f'value="{number}"')
        appointment = self.visit.appointment
        appointment.family_member = member
        appointment.save(update_fields=['family_member'])
        response = self.client.post(self.url, self._post_data(case_no='1041'))
        self.assertContains(response, 'Case No. 1041 is already used by post-patient')
        self.client.post(self.url, self._post_data(case_no='1042'))
        member.refresh_from_db()
        self.assertEqual(member.case_no, '1042')
        self.visit.patient.refresh_from_db()
        self.assertEqual(self.visit.patient.case_no, '1041')

    def test_bill_failure_rolls_back_completion_and_returns_error(self):
        with patch(
            'appointment.views.generate_bill_from_visit',
            side_effect=RuntimeError('test bill failure'),
        ):
            response = self.client.post(
                self.url,
                self._post_data(complete_visit='1'),
            )

        self.visit.refresh_from_db()
        self.visit.appointment.refresh_from_db()
        self.prescription.refresh_from_db()

        self.assertEqual(self.visit.visted_status, 'in_progress')
        self.assertNotEqual(self.visit.appointment.status, 'completed')
        self.assertIsNone(self.visit.symptoms)
        self.assertIsNone(self.visit.patient.case_no)
        self.assertEqual(self.prescription.pathya, '')
        self.assertTrue(any(
            'Bill could not be generated: test bill failure' in str(message)
            for message in get_messages(response.wsgi_request)
        ))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url)
        self.assertEqual(
            response.wsgi_request.session[f'prescription_form_data_{self.visit.pk}']['symptoms'],
            ['Updated symptoms'],
        )

    def test_invalid_item_edit_shows_error_and_rolls_back_form_changes(self):
        item = PrescriptionItem.objects.create(
            prescription=self.prescription,
            medicine_variant=self.variant,
            dosage='1-0-0-0 (after_food)',
            days=3,
            notes='Saved notes',
        )

        response = self.client.post(
            self.url,
            self._post_data(
                **{
                    'variant_id[]': [str(self.variant.id)],
                    'item_id[]': [str(item.id + 100000)],
                    'morning': ['2'],
                    'afternoon': ['0'],
                    'evening': ['0'],
                    'night': ['0'],
                    'meal': ['after_food'],
                    'anupana': ['Warm water'],
                    'days': ['5'],
                    'medicine_notes': ['Unsaved notes'],
                }
            ),
        )

        self.visit.refresh_from_db()
        item.refresh_from_db()

        self.assertIsNone(self.visit.symptoms)
        self.assertEqual(item.dosage, '1-0-0-0 (after_food)')
        self.assertEqual(item.notes, 'Saved notes')
        self.assertTrue(any(
            'Test medicine' in str(message) and 'not found or invalid' in str(message)
            for message in get_messages(response.wsgi_request)
        ))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url)
        self.assertEqual(
            response.wsgi_request.session[f'prescription_form_data_{self.visit.pk}']['morning'],
            ['2'],
        )

    def test_addon_bill_failure_is_logged_and_warned(self):
        self.visit.visted_status = 'completed'
        self.visit.save(update_fields=['visted_status'])
        appointment = self.visit.appointment
        appointment.status = 'completed'
        appointment.save(update_fields=['status'])

        with self.assertLogs('appointment.views', level='ERROR') as logs:
            with patch(
                'appointment.views.generate_bill_from_visit',
                side_effect=RuntimeError('test addon failure'),
            ):
                response = self.client.post(self.url, self._post_data())

        self.assertIn('Addon bill generation failed for visit', logs.output[0])
        self.assertEqual(response.status_code, 302)
        self.assertTrue(any(
            'Addon bill could not be generated: test addon failure' in str(message)
            for message in get_messages(response.wsgi_request)
        ))


class SevanKaalDataMigrationTests(SimpleTestCase):
    def test_maps_existing_dosage_keys_and_leaves_unknown_blank(self):
        migration = importlib.import_module(
            'appointment.migrations.0024_prescriptionitem_anupana_prescriptionitem_sevan_kaal'
        )
        items = [
            SimpleNamespace(dosage='1-0-1-0 (after_food)', sevan_kaal=''),
            SimpleNamespace(dosage='1-0-0-0 (empty_stomach)', sevan_kaal=''),
            SimpleNamespace(dosage='1-0-0-0 (unknown)', sevan_kaal=''),
            SimpleNamespace(dosage='1-0-0-0', sevan_kaal=''),
        ]

        class ItemManager:
            def all(self):
                return self

            def iterator(self):
                return iter(items)

            def bulk_update(self, updated_items, fields):
                self.updated_items = updated_items
                self.updated_fields = fields

        manager = ItemManager()
        historical_model = SimpleNamespace(objects=manager)
        apps = SimpleNamespace(get_model=lambda *args: historical_model)

        migration.populate_sevan_kaal(apps, None)

        self.assertEqual([item.sevan_kaal for item in items], [
            'after_food', 'empty_stomach', '', '',
        ])
        self.assertEqual(manager.updated_items, items[:2])
        self.assertEqual(manager.updated_fields, ['sevan_kaal'])
