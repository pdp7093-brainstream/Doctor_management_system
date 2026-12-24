from datetime import datetime, time, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import FamilyMember
from clinic.models import ClinicSettings
from doctor.hashid import encode_id
from doctor.models import InnerMember
from notifications.models import Notification
from .models import Appointment, Prescription, Visit
from .views import get_available_slots


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PatientCancelTests(TestCase):
    def setUp(self):
        self.enterContext(patch('notifications.emails._enqueue', side_effect=lambda deliver: deliver()))
        clinic = ClinicSettings.get()
        clinic.phone = '1234567890'
        clinic.email = 'clinic@example.com'
        clinic.address = '10 Park Road'
        clinic.working_days = 'mon,tue,wed,thu,fri,sat,sun'
        clinic.start_time, clinic.end_time = time(9), time(12)
        clinic.slot_duration = 30
        clinic.save()
        self.user = User.objects.create_user('patient')
        self.client.force_login(self.user)
        doctor = User.objects.create_user('doctor', first_name='Anita', last_name='Shah')
        self.doctor = InnerMember.objects.create(user=doctor, role='doctor', is_owner=True)
        self.start = timezone.make_aware(datetime.combine(timezone.localdate() + timedelta(days=2), time(10)))
        self.appt = Appointment.objects.create(
            patient=self.user.patient, doctor=self.doctor, booked_by=self.user,
            appointment_date=self.start.date(), time_slot=self.start.time(), notes='First consultation',
        )
        hid = encode_id(self.appt.pk)
        self.cancel = reverse('appointment:cancel_appointment', args=[hid])
        self.details = reverse('appointment:appointment_detail', args=[hid])
        self.dashboard = reverse('dashboard')

    def test_cutoff_and_past(self):
        for seconds in (59 * 60, 3599, 0, -1):
            with self.subTest(seconds=seconds), patch('django.utils.timezone.now', return_value=self.start - timedelta(seconds=seconds)):
                for url in (self.dashboard, self.details):
                    response = self.client.get(url)
                    self.assertNotContains(response, 'data-cancel-url=')
                    self.assertContains(response, 'To cancel now, call the clinic', count=int(seconds > 0))
                    if seconds > 0:
                        self.assertContains(response, '<a href="tel:1234567890">1234567890</a>')
                self.assertEqual(self.client.post(self.cancel).status_code, 400)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, 'pending')
        self.assertFalse(Notification.objects.exists())

    @override_settings(PATIENT_CANCEL_CUTOFF_HOURS=3)
    def test_cutoff_is_configurable(self):
        with patch('django.utils.timezone.now', return_value=self.start - timedelta(minutes=61)):
            for url in (self.dashboard, self.details):
                response = self.client.get(url)
                self.assertNotContains(response, 'data-cancel-url=')
                self.assertContains(response, 'until 3 hours before')
            self.assertEqual(self.client.post(self.cancel).status_code, 400)

    def test_cancel_61_minutes_before(self):
        with patch('django.utils.timezone.now', return_value=self.start - timedelta(minutes=61)):
            for url in (self.dashboard, self.details):
                response = self.client.get(url)
                self.assertContains(response, 'data-cancel-url=')
                self.assertContains(response, 'until 1 hour before')
                self.assertNotContains(response, 'To cancel now, call the clinic')
            self.assertEqual(self.client.post(self.cancel).status_code, 200)

    def test_exact_boundary_no_reason(self):
        with patch('django.utils.timezone.now', return_value=self.start - timedelta(minutes=60)):
            for url in (self.dashboard, self.details):
                self.assertContains(self.client.get(url), 'data-cancel-url=')
            self.assertEqual(self.client.post(self.cancel, {}, content_type='application/json').status_code, 200)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.cancellation_reason, '')
        self.assertEqual(self.appt.status, 'cancelled')

    def test_confirmed_releases_slot_and_alerts_once(self):
        self.appt.status = 'confirmed'
        self.appt.save()
        self.assertNotIn(time(10), get_available_slots(self.start.date(), self.doctor))
        with self.captureOnCommitCallbacks(execute=True):
            result = self.client.post(self.cancel, {'cancellation_reason': 'Other', 'other_reason': ' Travel delay '})
            self.assertTrue(result.json()['success'])
            self.assertEqual(self.client.post(self.cancel).status_code, 400)
        self.assertIn(time(10), get_available_slots(self.start.date(), self.doctor))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['clinic@example.com'])
        self.assertEqual(Notification.objects.filter(recipient=self.doctor.user, kind='patient_cancelled').count(), 1)
        response = self.client.get(self.details)
        for text in ('Travel delay', 'Book again', 'Anita Shah', 'First consultation', '10 Park Road', 'Open in Google Maps'):
            self.assertContains(response, text)
        self.assertNotContains(response, 'data-cancel-url=')

    def test_other_patient_forbidden(self):
        self.client.force_login(User.objects.create_user('other'))
        self.assertEqual(self.client.post(self.cancel).status_code, 403)
        self.assertEqual(self.client.get(self.details).status_code, 403)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, 'pending')

    def test_legacy_booking_and_clinic_rejection(self):
        member = FamilyMember.objects.create(patient=self.user.patient, name='Dev Shah', relation='Brother')
        Appointment.objects.filter(pk=self.appt.pk).update(
            created_at=None, family_member=member, status='cancelled',
            cancellation_reason='Doctor on leave', booked_by=self.doctor.user, notes='Staff only',
        )
        response = self.client.get(self.details)
        for text in ('Not recorded', 'Dev Shah', 'Doctor on leave', 'Book again'):
            self.assertContains(response, text)
        self.assertNotContains(response, 'Staff only')
        self.assertNotContains(response, 'data-cancel-url=')
        self.appt.emails.create(kind='booking_requested', status='sent')
        self.assertNotContains(self.client.get(self.details), 'Not recorded')

    def test_archived_appointment_not_available(self):
        self.appt.is_archived = True
        self.appt.save()
        self.assertEqual(self.client.post(self.cancel).status_code, 404)
        self.assertEqual(self.client.get(self.details).status_code, 404)
        self.assertNotContains(self.client.get(self.dashboard), 'data-cancel-url=')

    def test_completed_prescription(self):
        self.appt.status = 'completed'
        self.appt.save()
        visit = Visit.objects.create(appointment=self.appt, patient=self.appt.patient, doctor=self.doctor)
        Prescription.objects.create(visit=visit)
        self.assertEqual(self.client.post(self.cancel).status_code, 400)
        response = self.client.get(self.details)
        self.assertContains(response, 'View Prescription')
        self.assertNotContains(response, 'data-cancel-url=')
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, 'completed')
