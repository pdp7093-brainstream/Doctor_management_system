from smtplib import SMTPException
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from .models import EmailSettings


@override_settings(EMAIL_BACKEND='notifications.mail_backend.EmailBackend',
                   EMAIL_FALLBACK_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class MailBackendTests(TransactionTestCase):
    def setUp(self):
        EmailSettings.clear_cache()
        self.addCleanup(EmailSettings.clear_cache)

    @patch('notifications.mail_backend.SMTPBackend')
    def test_send_time_selection_and_password_storage(self, smtp):
        smtp.return_value.send_messages.return_value = 1
        backend = mail.get_connection()
        backend.send_messages([mail.EmailMessage('Fallback', to=['test@example.org'])])
        self.assertEqual(len(mail.outbox), 1)
        config = EmailSettings.objects.create(smtp_password='test-secret')
        backend.send_messages([mail.EmailMessage('Blank host', to=['test@example.org'])])
        self.assertEqual(len(mail.outbox), 2)
        config.smtp_host = 'smtp.example.org'
        config.from_name, config.from_email = 'Clinic', 'office@example.org'
        config.reply_to = 'help@example.org'
        config.save()
        config.refresh_from_db()
        config.save()
        with connection.cursor() as cursor:
            cursor.execute('SELECT smtp_password FROM notifications_emailsettings')
            self.assertNotIn('test-secret', cursor.fetchone()[0])
        msg = mail.EmailMessage('Database', to=['test@example.org'])
        with self.assertNumQueries(1):
            backend.send_messages([msg])
            backend.send_messages([msg])
        self.assertEqual(smtp.call_args.kwargs['password'], 'test-secret')
        self.assertEqual(msg.from_email, 'Clinic <office@example.org>')
        self.assertEqual(msg.reply_to, ['help@example.org'])


class EmailAdminTests(TestCase):
    def setUp(self):
        EmailSettings.clear_cache()
        self.admin = User.objects.create_superuser('admin', 'admin@example.org', 'test')
        self.client.force_login(self.admin)
        self.url = reverse('admin:notifications_emailsettings_change', args=[1])
        self.add_url = reverse('admin:notifications_emailsettings_add')
        self.data = {'smtp_host': 'smtp.example.org', 'smtp_port': 587, 'use_tls': 'on', 'timeout': 10}

    def test_write_only_and_test_button(self):
        response = self.client.post(self.add_url, {**self.data, 'replacement': 'secret-value', '_send_test': '1'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(mail.outbox[0].to, [self.admin.email])
        config = EmailSettings.objects.get()
        page = self.client.get(self.url)
        self.assertContains(page, 'Send test email')
        self.assertContains(page, '•••• set')
        self.assertNotContains(page, 'secret-value')
        self.assertNotContains(page, config.smtp_password)
        self.assertEqual(self.client.get(self.add_url).status_code, 403)
        with patch('notifications.admin.EmailMessage.send', side_effect=SMTPException('Login denied')):
            response = self.client.post(self.url, {**self.data, '_send_test': '1'}, follow=True)
        self.assertContains(response, 'Login denied')
        self.assertEqual(EmailSettings.objects.get().smtp_password.reveal(), 'secret-value')

    def test_only_superusers(self):
        staff = User.objects.create_user('staff', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(self.add_url).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin:notifications_emailsettings_changelist')).status_code, 403)
