from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from doctor.models import InnerMember


class SettingsTests(TestCase):
    def login_staff(self, role='doctor', owner=False):
        user = User.objects.create_user(username=f'{role}-{owner}')
        InnerMember.objects.create(user=user, role=role, is_owner=owner)
        self.client.force_login(user)

    def test_clinic_links_and_save(self):
        self.login_staff(owner=True)
        url = reverse('panel_settings', query={'tab': 'clinic'})
        for name in ('clinic:settings', 'doctor:settings'):
            self.assertRedirects(self.client.get(reverse(name)), url)
        self.assertRedirects(self.client.post(url, {
            'clinic_name': 'Clinic', 'start_time': '09:00', 'end_time': '17:00',
            'lunch_start': '12:00', 'lunch_end': '13:00',
        }), url)
        self.assertContains(self.client.get(url), 'value="Clinic"')

    def test_paper_defaults_and_access(self):
        self.login_staff(owner=True)
        url = reverse('panel_settings', query={'tab': 'print'})
        self.assertRedirects(self.client.post(url, {'case_file': 'on'}), url)
        self.assertContains(self.client.get(url), 'name="case_file" checked')
        self.login_staff()
        self.assertNotContains(self.client.get(url), 'name="case_file" checked')
        self.assertEqual(self.client.get('/settings/?tab=clinic').status_code, 403)
        self.login_staff('biller')
        for tab in ('payment', 'print', 'clinic'):
            target = reverse('panel_settings', query={'tab': tab})
            self.assertEqual(self.client.get(target).status_code, 403)
            self.assertEqual(self.client.post(target).status_code, 403)

    def test_next_bill_preview_and_state(self):
        from billing.models import BillSequence
        from clinic.models import ClinicSettings

        self.login_staff(owner=True)
        clinic = ClinicSettings.get()
        clinic.bill_prefix = 'AY'
        clinic.state = 'Gujarat (IN)'
        clinic.save()
        BillSequence.objects.update_or_create(name='bill_numbers', defaults={'last_number': 40})
        page = self.client.get(reverse('panel_settings'))
        self.assertContains(page, 'AY-0041', count=2)
        self.assertContains(page, '<option selected>Gujarat</option>')
        self.assertNotContains(page, 'Gujarat (IN)')
        self.assertEqual(BillSequence.next_bill_number(), 'AY-0041')
