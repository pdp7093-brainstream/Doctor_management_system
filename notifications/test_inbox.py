from datetime import time, timedelta

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from appointment.models import Appointment
from doctor.models import InnerMember
from medicine.models import Medicine, MedicineVariant
from .emails import appointment_email, staff_invite
from .models import Notification
from .services import notify


class InboxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.doctor = User.objects.create_user('doc')
        cls.biller = User.objects.create_user('biller')
        cls.patient = User.objects.create_user('patient')
        InnerMember.objects.create(user=cls.doctor, role='doctor', is_owner=True)
        InnerMember.objects.create(user=cls.biller, role='biller')

    def setUp(self):
        self.client.force_login(self.biller)

    def test_dedupe_per_recipient_until_resolved(self):
        for text in ('one', 'two'):
            notify('low_stock', [self.doctor, self.biller], 'Stock', text, '/medicine/',
                   important=True, dedupe_key='low_stock:variant:1')
        self.assertEqual(Notification.objects.filter(body='two').count(), 2)
        Notification.objects.filter(recipient=self.biller).update(resolved_at=timezone.now())
        notify('low_stock', [self.doctor, self.biller], 'Stock', 'three', '/medicine/',
               important=True, dedupe_key='low_stock:variant:1')
        self.assertEqual(Notification.objects.count(), 3)
        self.assertEqual(Notification.objects.unread().count(), 2)

    def test_important_survives_clear_and_mark_all(self):
        for kind in ['low_stock', 'appointment_request']:
            notify(kind, [self.doctor, self.biller], kind, 'body', '/', important=kind == 'low_stock')
        self.client.post(reverse('notifications:mark_all_read'))
        self.client.post(reverse('notifications:clear_all'))
        self.assertEqual(Notification.objects.active().get(recipient=self.biller).kind, 'low_stock')
        self.assertEqual(Notification.objects.unread().count(), 2)
        self.assertEqual(Notification.objects.filter(recipient=self.doctor, cleared_at=None).count(), 2)

    def test_stock_lifecycle(self):
        variant = MedicineVariant.objects.create(
            medicine=Medicine.objects.create(name='Sample', short_name='S'),
            power='10 mg', stock=15, low_stock_alert=10, cost_price=1,
        )
        for stock, expected in [(10, 'low_stock'), (9, 'low_stock'), (0, 'out_of_stock')]:
            variant.stock = stock
            variant.save(update_fields=['stock'])
            self.assertEqual(Notification.objects.active().count(), 2)
            self.assertEqual(Notification.objects.filter(kind=expected, is_important=True).count(), 2)
            if stock == 10:
                self.client.post(reverse('notifications:mark_all_read'))
            self.assertEqual(Notification.objects.unread().count(), 1 if stock else 2)
        variant.stock = 11
        variant.save()
        self.assertFalse(Notification.objects.active().exists())
        self.assertEqual(Notification.objects.filter(resolved_at__isnull=False).count(), 2)
        self.assertIsNone(variant.low_stock_alert_sent_at)

    def test_staff_doctors_only(self):
        staff_invite(self.biller)
        item = Notification.objects.get(kind='staff_created')
        self.assertEqual(item.recipient, self.doctor)

    def test_appointment_events_reach_both_roles_without_email(self):
        appointment = Appointment.objects.create(patient=self.patient.patient,
                                                 appointment_date=timezone.localdate(), time_slot=time(10))
        appointment_email(appointment, 'booking_requested')
        appointment_email(appointment, 'patient_cancelled_alert')
        for kind in ['appointment_request', 'patient_cancelled']:
            self.assertCountEqual(Notification.objects.filter(kind=kind).values_list('recipient_id', flat=True),
                                  [self.doctor.pk, self.biller.pk])

    def test_feed_and_read_are_private(self):
        notify('staff_created', [self.doctor], 'Private', 'body', '/')
        private = Notification.objects.get()
        for number in range(7):
            notify('appointment_request', [self.biller], str(number), 'body', '/appointment/')
        url = reverse('notifications:feed')
        data = self.client.get(url).json()
        self.assertEqual(data['unread_count'], 7)
        self.assertEqual([row['title'] for row in data['items']], list('65432'))
        self.assertEqual(self.client.post(reverse('notifications:read', args=[private.pk])).status_code, 404)
        self.assertEqual(self.client.post(data['items'][0]['read_url']).json()['url'], '/appointment/')
        self.assertEqual(self.client.get(url).json()['unread_count'], 6)
        self.client.force_login(self.patient)
        self.assertEqual(self.client.get(url).status_code, 302)

    @override_settings(DEBUG=True)  # Render source assets without requiring collectstatic.
    def test_inbox_tabs_and_pagination(self):
        for _ in range(11):
            notify('appointment_request', [self.biller], 'Request', 'body', '/')
        notify('low_stock', [self.biller], 'Urgent', 'body', '/', important=True)
        url = reverse('notifications:inbox')
        self.assertContains(self.client.get(url), 'paginationWrapper')
        self.assertEqual(len(self.client.get(url + '?page=2').context['page_obj']), 2)
        self.assertNotContains(self.client.get(url + '?tab=important'), 'Request</strong>')
        self.client.post(reverse('notifications:mark_all_read'))
        self.assertContains(self.client.get(url + '?tab=unread'), 'No unread notifications')

    def test_cleanup_uses_terminal_dates(self):
        old = timezone.now() - timedelta(days=61)
        for values in ({'cleared_at': old}, {'resolved_at': old}, {'cleared_at': timezone.now()}, {}):
            Notification.objects.create(recipient=self.doctor, kind='low_stock', title='Stock',
                                        body='Sample', url='/', **values)
        Notification.objects.update(created_at=old)
        call_command('cleanup_notifications')
        self.assertEqual(Notification.objects.count(), 2)
