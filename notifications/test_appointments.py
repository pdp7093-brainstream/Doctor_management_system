from datetime import time, timedelta
from importlib import import_module

from django.apps import apps
from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from appointment.models import Appointment
from doctor.hashid import encode_id
from doctor.models import InnerMember
from .emails import appointment_email
from .models import Notification


class AppointmentNoticeTests(TestCase):
    def setUp(self):
        self.doctor = User.objects.create_user('doctor')
        self.desk = User.objects.create_user('desk')
        InnerMember.objects.create(user=self.doctor, role='doctor', is_owner=True)
        InnerMember.objects.create(user=self.desk, role='biller')
        self.appt = Appointment.objects.create(
            patient=User.objects.create_user('patient').patient,
            appointment_date=timezone.localdate() + timedelta(days=2), time_slot=time(10),
        )
        self.hid = encode_id(self.appt.pk)
        self.url = reverse('appointment:manage_appointments') + '?open=' + self.hid
        appointment_email(self.appt, 'booking_requested')
        self.client.force_login(self.desk)

    def test_reject_resolves_both_recipients_and_refreshes_detail(self):
        notice = self.appt.notifications.get(recipient=self.desk)
        self.assertEqual(notice.url, self.url)
        read = reverse('notifications:read', args=[notice.pk])
        result = self.client.post(read).json()
        self.assertEqual(result['unread_count'], 0)
        self.assertIn('data-confirm-appointment', result['detail'])
        self.assertIn('data-reject-appointment', result['detail'])
        self.assertEqual(Notification.objects.unread().count(), 1)
        response = self.client.post(reverse('appointment:reject_appointment', args=[self.hid]),
                                    {'cancellation_reason': 'Clinic closed'},
                                    HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertTrue(response.json()['success'])
        resolved = self.appt.notifications.filter(resolved_at__isnull=False, outcome='Rejected by Clinic')
        self.assertCountEqual(resolved.values_list('recipient_id', flat=True), [self.doctor.pk, self.desk.pk])
        for user in (self.doctor, self.desk):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse('notifications:feed')).json()['unread_count'], 0)
            self.assertContains(self.client.get(reverse('notifications:inbox')), 'Handled · Rejected by Clinic')
            read = reverse('notifications:read', args=[resolved.get(recipient=user).pk])
            detail = self.client.post(read).json()['detail']
            self.assertIn('>Rejected</span>', detail)
            self.assertIn('View appointment', detail)
            self.assertNotIn('data-reject-appointment', detail)

    def test_confirmation_keeps_original_decision_after_completion(self):
        for status in ('confirmed', 'completed'):
            self.appt.status = status
            self.appt.save(update_fields=['status'])
        self.assertEqual(self.appt.notifications.filter(outcome='Confirmed by Clinic').count(), 2)

    def test_patient_cancellation_links_to_same_appointment(self):
        self.client.force_login(self.appt.patient.user)
        response = self.client.post(reverse('appointment:cancel_appointment', args=[self.hid]),
                                    {'cancellation_reason': 'Travel'})
        self.assertTrue(response.json()['success'])
        self.assertEqual(self.appt.notifications.filter(outcome='Cancelled by Patient').count(), 2)
        self.assertEqual(self.appt.notifications.unread().filter(kind='patient_cancelled', url=self.url).count(), 2)

    def test_open_uses_all_and_checks_scope(self):
        self.assertEqual(self.client.get(self.url + '&status=pending').context['status'], 'all')
        other = User.objects.create_user('other')
        self.appt.doctor = InnerMember.objects.create(user=other, role='doctor')
        self.appt.save(update_fields=['doctor'])
        self.client.force_login(self.doctor)
        for endpoint in ('appointment_detail_modal', 'confirm_appointment', 'reject_appointment'):
            url = reverse('appointment:' + endpoint, args=[self.hid])
            self.assertEqual(self.client.post(url).status_code, 404)
        notice = self.appt.notifications.get(recipient=self.doctor)
        detail = self.client.post(reverse('notifications:read', args=[notice.pk])).json()['detail']
        self.assertNotIn('data-confirm-appointment', detail)

    def test_legacy_links(self):
        appointment_email(self.appt, 'patient_cancelled_alert')
        self.appt.notifications.update(url='/appointment/manage_appointments/', appointment=None)
        migration = import_module('notifications.migrations.0004_link_appointment_notifications')
        migration.link_appointments(apps, connection.schema_editor())
        self.assertEqual(self.appt.notifications.filter(url=self.url).count(), 4)
