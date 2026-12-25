from datetime import time, timedelta
from smtplib import SMTPException
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.core import mail
from django.db import transaction
from django.test import TestCase, TransactionTestCase, RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.emails import send_welcome_email
from accounts.services.invites import send_patient_invite_email
from appointment.models import Appointment
from clinic.models import ClinicSettings
from doctor.hashid import encode_id
from doctor.models import DoctorLeave, InnerMember
from medicine.models import Medicine, MedicineVariant
from .emails import send
from .models import EmailLog


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class NotificationTests(TestCase):
    def setUp(self):
        self.enterContext(patch('notifications.emails._enqueue', side_effect=lambda deliver: deliver()))
        clinic = ClinicSettings.get()
        clinic.email = 'desk@example.com'
        clinic.clinic_name = 'Demo'
        clinic.address = 'One Road'
        clinic.working_days = 'mon,tue,wed,thu,fri,sat,sun'
        clinic.save()
        self.owner = User.objects.create_user('owner', 'owner@example.com')
        self.doctor = InnerMember.objects.create(user=self.owner, role='doctor', is_owner=True)
        self.user = User.objects.create_user('patient', 'patient@example.com')
        self.day = timezone.localdate() + timedelta(days=4)

    def post(self, name, data, *args, json=False):
        options = {'content_type': 'application/json'} if json else {}
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse(name, args=args), data, **options)

    def message(self, kind, to):
        log = EmailLog.objects.get(kind=kind)
        self.assertEqual(log.status, 'sent', log.error)
        message = next(m for m in mail.outbox if m.subject == log.subject)
        self.assertEqual(message.to, [to])
        self.assertNotIn('private note', message.message().as_string())
        self.assertNotIn('private note', message.body + message.alternatives[0][0])
        return message.body

    def booking(self, online):
        self.client.force_login(self.user if online else self.owner)
        with patch('appointment.views.get_available_slots', return_value=[time(10)]):
            self.post('appointment:appointment' if online else 'appointment:add_appointment', {
                'date': self.day, 'appointment_date': self.day, 'time_slot': '10:00',
                'patient_selection': f'patient_{self.user.patient.pk}',
                'message': 'private note', 'notes': 'private note',
            })
        body = self.message('booking_requested', self.user.email)
        self.assertIn('Pending', body)
        self.assertIn('10:00 AM', body)
        self.assertIn('http://testserver/appointment/manage_appointments/?status=pending',
                      self.message('new_request_alert', 'desk@example.com'))
        self.assertEqual(EmailLog.objects.filter(appointment=Appointment.objects.get()).count(), 2)

    def test_online_booking(self):
        self.booking(True)

    def test_clinic_booking(self):
        self.booking(False)

    def transition(self, name, patient=False, actor=None):
        appointment = Appointment.objects.create(patient=self.user.patient, doctor=self.doctor,
                                                 appointment_date=self.day, time_slot=time(10))
        self.client.force_login(self.user if patient else (actor or self.owner))
        self.post(name, {'cancellation_reason': 'private note' if patient else 'Office closed'},
                  encode_id(appointment.pk), json=True)
        self.assertEqual(len(mail.outbox), 1)

    def test_confirmation(self):
        self.transition('appointment:confirm_appointment')
        body = self.message('appointment_confirmed', self.user.email)
        self.assertIn('One Road', body)
        self.assertIn('https://www.google.com/maps/', body)

    def test_rejection(self):
        self.transition('appointment:reject_appointment')
        body = self.message('appointment_rejected', self.user.email)
        self.assertIn('Office closed', body)
        self.assertIn('Book again', body)

    def test_clinic_cancel(self):
        self.transition('doctor:cancel_appointment')
        body = self.message('appointment_cancelled', self.user.email)
        self.assertIn('Office closed', body)
        self.assertIn('Book again', body)

    def test_patient_cancel(self):
        self.transition('appointment:cancel_appointment', True)
        self.assertIn('slot is free', self.message('patient_cancelled_alert', 'desk@example.com'))

    def test_stock_cycle(self):
        variant = MedicineVariant.objects.create(
            medicine=Medicine.objects.create(name='Sample', short_name='S'),
            power='5 mg', stock=12, cost_price=1, low_stock_alert=10,
        )
        for stock, count in [(10, 1), (9, 1), (14, 1), (8, 2)]:
            with self.captureOnCommitCallbacks(execute=True):
                variant.stock = stock
                variant.save(update_fields=['stock'])
            variant.refresh_from_db()
            self.assertEqual(bool(variant.low_stock_alert_sent_at), stock <= 10)
            self.assertEqual(len(mail.outbox), count)
        self.assertIn('Sample (5 mg)', mail.outbox[-1].body)
        self.assertIn('/medicine/edit/', mail.outbox[-1].body)

    def test_biller_invite(self):
        self.client.force_login(self.owner)
        self.post('doctor:add_staff', {'username': 'cashier', 'name': 'Cashier',
                  'email': 'cash@example.com', 'password': 'Original123!'}, json=True)
        body = self.message('account_invite', 'cash@example.com')
        self.assertIn('cashier', body)
        self.assertNotIn('Original123!', body)
        self.client.logout()
        path = urlsplit(body.split()[-1]).path
        response = self.client.get(path, follow=True)
        self.assertTrue(response.context['validlink'])
        password = 'Another123!abc'
        self.client.post(response.request['PATH_INFO'], {'new_password1': password, 'new_password2': password})
        self.assertTrue(User.objects.get(username='cashier').check_password(password))

    def test_doctor_approval(self):
        self.client.force_login(self.owner)
        user = User.objects.create_user('newdoc', 'doc@example.com', is_active=False)
        member = InnerMember.objects.create(user=user, role='doctor')
        self.post('doctor:approve_doctor', {}, member.pk)
        self.assertIn('newdoc', self.message('account_invite', user.email))

    def test_existing_emails(self):
        request = RequestFactory().get('/')
        with self.captureOnCommitCallbacks(execute=True):
            send_welcome_email(request, self.user)
            send_patient_invite_email(self.user.patient, request, self.owner)
        self.assertIn('Namaste', self.message('welcome', self.user.email))
        self.assertIn('48 hours', self.message('patient_invite', self.user.email))

    def test_reset_and_otp(self):
        self.post('password_reset', {'email': self.user.email})
        self.assertIn('/reset/', self.message('password_reset', self.user.email))
        self.post('doctor:forgot_password', {'username': self.owner.username})
        self.assertEqual(EmailLog.objects.get(kind='reset_otp').status, 'sent')

    @patch('notifications.emails.EmailMultiAlternatives.send', side_effect=SMTPException('offline'))
    def test_reset_failure(self, mocked):
        response = self.post('password_reset', {'email': self.user.email})
        self.assertRedirects(response, reverse('password_reset_done'), fetch_redirect_response=False)
        self.assertIn('offline', EmailLog.objects.get(status='failed').error)

    def test_skip_and_rollback(self):
        with self.captureOnCommitCallbacks(execute=True):
            send('booking_requested', ' ', {})
            with transaction.atomic():
                send('booking_requested', self.user.email, {})
                transaction.set_rollback(True)
            self.assertFalse(EmailLog.objects.exists())
        self.assertEqual(EmailLog.objects.get().status, 'skipped')
        self.assertFalse(mail.outbox)

    def test_biller_cancellation(self):
        biller = User.objects.create_user('biller')
        InnerMember.objects.create(user=biller, role='biller')
        self.transition('appointment:cancel_appointment', actor=biller)
        self.message('appointment_cancelled', self.user.email)

    def test_patient_cannot_cancel_someone_elses_booking(self):
        appointment = Appointment.objects.create(patient=self.user.patient, doctor=self.doctor,
                                                 appointment_date=self.day, time_slot=time(10))
        self.client.force_login(User.objects.create_user('other'))
        response = self.post('appointment:cancel_appointment', {'cancellation_reason': 'cancel'},
                             encode_id(appointment.pk), json=True)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(mail.outbox)

    def test_leave_cancellation(self):
        self.client.force_login(self.owner)
        Appointment.objects.create(patient=self.user.patient, doctor=self.doctor,
                                   appointment_date=self.day, time_slot=time(10))
        self.post('doctor:manage_leaves', {'from_date': self.day, 'leave_type': 'full_day',
                                           'reason': 'Office closed'})
        self.assertIn('Office closed', self.message('appointment_cancelled', self.user.email))

    def test_leave_preview_range_and_cancellation(self):
        self.client.force_login(self.owner)
        appointment = Appointment.objects.create(patient=self.user.patient, doctor=self.doctor,
                                                 appointment_date=self.day, time_slot=time(10))
        data = {'from_date': self.day, 'to_date': self.day + timedelta(days=2),
                'leave_type': 'full_day', 'reason': 'Closed'}
        preview = reverse('doctor:leave_appointment_preview')
        self.assertEqual(self.client.get(preview, data).json()['count'], 1)
        self.assertEqual(self.client.get(preview, {**data, 'leave_type': 'second_half'}).json()['count'], 0)
        self.post('doctor:manage_leaves', data)
        self.assertEqual(self.client.get(preview, data).json()['count'], 0)
        page = self.client.get(reverse('doctor:manage_leaves'))
        self.assertContains(page, '· 3 days')
        self.assertContains(page, 'value="full_day" selected')
        ids = list(DoctorLeave.objects.order_by('date').values_list('pk', flat=True))
        self.post('doctor:delete_leave', {'leave_id': ids}, ids[0])
        self.assertFalse(DoctorLeave.objects.exists())
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, 'cancelled')

    def test_leave_date_boundary(self):
        self.client.force_login(self.owner)
        today = timezone.localdate()
        data = {'leave_type': 'full_day', 'reason': 'Closed'}
        self.post('doctor:manage_leaves', {**data, 'from_date': today - timedelta(days=1)})
        self.assertFalse(DoctorLeave.objects.exists())
        self.post('doctor:manage_leaves', {**data, 'from_date': today})
        self.assertEqual(DoctorLeave.objects.get().date, today)

    def test_billing_booking(self):
        self.client.force_login(self.owner)
        self.post('billing:add_bill', {'patient_id': self.user.patient.pk, 'name': 'Sample',
                  'phone': '1234567890', 'appointment_date': self.day, 'appointment_time': '10:00'})
        self.message('booking_requested', self.user.email)
        self.message('new_request_alert', 'desk@example.com')

    @patch('notifications.emails.EmailMultiAlternatives.send', side_effect=SMTPException('offline'))
    def test_invite_failure_restores_timestamp(self, mocked):
        with self.captureOnCommitCallbacks(execute=True):
            send_patient_invite_email(self.user.patient, RequestFactory().get('/'), self.owner)
        self.user.patient.refresh_from_db()
        self.assertIsNone(self.user.patient.invite_sent_at)
        self.assertEqual(EmailLog.objects.get().status, 'failed')

    def test_owner_setup_invite_after_login(self):
        self.doctor.is_owner = False
        self.doctor.save()
        session = self.client.session
        session['setup_clinic'] = {'clinic_name': 'Demo', 'email': 'new@example.com'}
        session.save()
        self.post('clinic:setup_owner', {'username': 'owner2', 'password': 'Sample123!',
                                         'password2': 'Sample123!'})
        body = self.message('account_invite', 'new@example.com')
        self.client.logout()
        response = self.client.get(urlsplit(body.split()[-1]).path, follow=True)
        self.assertTrue(response.context['validlink'])

    @patch('notifications.emails.EmailMultiAlternatives.send', side_effect=SMTPException('offline'))
    def test_otp_failure(self, mocked):
        response = self.post('doctor:forgot_password', {'username': self.owner.username})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(EmailLog.objects.get(kind='reset_otp').status, 'failed')

    def test_welcome_set_password(self):
        with self.captureOnCommitCallbacks(execute=True):
            send_welcome_email(RequestFactory().get('/'), self.user, added_by_clinic=True)
        self.assertIn('/reset/', self.message('welcome', self.user.email))

    def test_biller_confirmation(self):
        biller = User.objects.create_user('biller')
        InnerMember.objects.create(user=biller, role='biller')
        self.transition('appointment:confirm_appointment', actor=biller)
        self.message('appointment_confirmed', self.user.email)

    def test_admin_staff_creation_and_read_only_log(self):
        from django.contrib import admin
        user = User.objects.create_user('admincreated', 'admincreated@example.com')
        member = InnerMember(user=user, role='doctor')
        request = RequestFactory().get('/')
        request.user = self.owner
        with self.captureOnCommitCallbacks(execute=True):
            admin.site._registry[InnerMember].save_model(request, member, None, False)
        self.message('account_invite', user.email)
        log_admin = admin.site._registry[EmailLog]
        self.assertFalse(log_admin.has_add_permission(request))
        self.assertFalse(log_admin.has_change_permission(request))
        self.assertFalse(log_admin.has_delete_permission(request))


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class EmailWorkerTests(TransactionTestCase):
    def test_commit_submits_to_worker_and_closes_connections(self):
        from threading import get_ident
        from django.db import connections
        from . import emails

        ClinicSettings.get()
        caller = get_ident()
        submit = emails._executor.submit
        futures = []
        closed = []

        def schedule(*args):
            futures.append(submit(*args))

        def close_worker():
            close_all()
            closed.append(get_ident())

        close_all = connections.close_all
        with patch.object(emails._executor, 'submit', side_effect=schedule), patch.object(
            connections, 'close_all', side_effect=close_worker
        ):
            with transaction.atomic():
                send('booking_requested', 'patient@example.org', {})
                self.assertFalse(futures)
            futures[0].result(timeout=5)
            self.assertEqual(EmailLog.objects.get().status, 'sent')
            with patch('notifications.emails.EmailMultiAlternatives.send', side_effect=SMTPException('offline')):
                send('booking_requested', 'patient@example.org', {})
                futures[1].result(timeout=5)
            self.assertTrue(EmailLog.objects.filter(status='failed', error__contains='offline').exists())
        self.assertEqual(len(closed), 2)
        self.assertNotIn(caller, closed)
