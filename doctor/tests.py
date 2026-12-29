import json
from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
from django.utils import timezone
from doctor.models import InnerMember
from accounts.models import Patient, FamilyMember


class ManagePatientsFilterTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.doctor_user = User.objects.create_user(
            username='doctor_test',
            password='password123',
            first_name='Dr',
            last_name='Who',
        )
        InnerMember.objects.create(
            user=self.doctor_user,
            role='doctor',
            is_owner=True,
        )
        Patient.objects.filter(user=self.doctor_user).delete()
        self.client.force_login(self.doctor_user)

        # Patient 1: Active password, male, has phone, name starts with 'A'
        self.u1 = User.objects.create_user(
            username='alice_user',
            password='usablepassword',
            first_name='Alice',
            last_name='Anderson',
            email='alice@example.com',
        )
        self.p1 = Patient.objects.get(user=self.u1)
        self.p1.phone = '1112223333'
        self.p1.gender = 'female'
        self.p1.save()

        # Patient 2: Unusable password, invited with invite_sent_at, male, no phone, name starts with 'B'
        self.u2 = User.objects.create_user(
            username='bob_user',
            first_name='Bob',
            last_name='Brown',
            email='bob@example.com',
        )
        self.u2.set_unusable_password()
        self.u2.save()
        self.p2 = Patient.objects.get(user=self.u2)
        self.p2.phone = None
        self.p2.gender = 'male'
        self.p2.invite_sent_at = timezone.now()
        self.p2.save()

        # Patient 3: Unusable password, no invite sent, no phone, other gender, name starts with 'C'
        self.u3 = User.objects.create_user(
            username='charlie_user',
            first_name='Charlie',
            last_name='Chaplin',
        )
        self.u3.set_unusable_password()
        self.u3.save()
        self.p3 = Patient.objects.get(user=self.u3)
        self.p3.phone = None
        self.p3.gender = 'other'
        self.p3.save()

        # Family member for p1: no user account, has phone, name starts with 'D'
        self.f1 = FamilyMember.objects.create(
            patient=self.p1,
            name='David Anderson',
            phone='4445556666',
            gender='male',
            relation='Son',
        )

    def test_manage_patients_all(self):
        url = reverse('doctor:manage_patients')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['patients'].object_list), 4)
        self.assertEqual(response.context['active_filter_count'], 0)

    def test_filter_login_status(self):
        url = reverse('doctor:manage_patients')

        # Active
        resp = self.client.get(url, {'login_status': 'active'})
        names = [p['name'] for p in resp.context['patients'].object_list]
        self.assertEqual(names, ['Alice Anderson'])
        self.assertEqual(resp.context['active_filter_count'], 1)

        # Invited
        resp = self.client.get(url, {'login_status': 'invited'})
        names = [p['name'] for p in resp.context['patients'].object_list]
        self.assertEqual(names, ['Bob Brown'])

        # No login (Charlie and David)
        resp = self.client.get(url, {'login_status': 'none'})
        names = [p['name'] for p in resp.context['patients'].object_list]
        self.assertEqual(sorted(names), ['Charlie Chaplin', 'David Anderson'])

    def test_filter_phone(self):
        url = reverse('doctor:manage_patients')

        # Has phone
        resp = self.client.get(url, {'phone': 'has_phone'})
        names = [p['name'] for p in resp.context['patients'].object_list]
        self.assertEqual(sorted(names), ['Alice Anderson', 'David Anderson'])

        # No phone
        resp = self.client.get(url, {'phone': 'no_phone'})
        names = [p['name'] for p in resp.context['patients'].object_list]
        self.assertEqual(sorted(names), ['Bob Brown', 'Charlie Chaplin'])

    def test_filter_gender(self):
        url = reverse('doctor:manage_patients')

        # Male (Bob Brown, David Anderson)
        resp = self.client.get(url, {'gender': 'male'})
        names = [p['name'] for p in resp.context['patients'].object_list]
        self.assertEqual(sorted(names), ['Bob Brown', 'David Anderson'])

        # Female (Alice Anderson)
        resp = self.client.get(url, {'gender': 'female'})
        names = [p['name'] for p in resp.context['patients'].object_list]
        self.assertEqual(names, ['Alice Anderson'])

    def test_filter_letter(self):
        url = reverse('doctor:manage_patients')

        # First letter 'A'
        resp = self.client.get(url, {'letter': 'A'})
        names = [p['name'] for p in resp.context['patients'].object_list]
        self.assertEqual(names, ['Alice Anderson'])

        # First letter 'D'
        resp = self.client.get(url, {'letter': 'D'})
        names = [p['name'] for p in resp.context['patients'].object_list]
        self.assertEqual(names, ['David Anderson'])

    def test_combined_filters_and_pagination_query(self):
        url = reverse('doctor:manage_patients')
        resp = self.client.get(url, {'login_status': 'active', 'gender': 'female', 'letter': 'A'})
        self.assertEqual(resp.context['active_filter_count'], 3)
        self.assertIn('login_status=active', resp.context['pagination_query'])
        self.assertIn('gender=female', resp.context['pagination_query'])
        self.assertIn('letter=A', resp.context['pagination_query'])
        self.assertEqual(len(resp.context['filter_chips']), 3)


class BillerPermissionLeakTests(TestCase):
    def setUp(self):
        from clinic.models import ClinicSettings
        ClinicSettings.objects.create()
        self.owner_user = User.objects.create_user(username='owner_perm_test', password='password123')
        InnerMember.objects.create(user=self.owner_user, role='doctor', is_owner=True)
        self.biller_user = User.objects.create_user(username='biller_perm_test', password='password123')
        InnerMember.objects.create(user=self.biller_user, role='biller')
        patient_user = User.objects.create_user(username='patient_perm_test', password='password123')
        self.patient = Patient.objects.get(user=patient_user)

    def test_biller_cannot_cancel_unassigned_appointment(self):
        import json
        from datetime import time
        from appointment.models import Appointment
        from doctor import hashid

        appointment = Appointment.objects.create(
            patient=self.patient,
            doctor=None,
            appointment_date=timezone.localdate(),
            time_slot=time(10, 0),
            status='pending',
        )
        url = reverse('doctor:cancel_appointment', kwargs={'hid': hashid.encode_id(appointment.id)})

        self.client.force_login(self.biller_user)
        response = self.client.post(
            url,
            data=json.dumps({'cancellation_reason': 'test'}),
            content_type='application/json',
        )
        self.assertRedirects(response, reverse('billing:bill_list'), fetch_redirect_response=False)
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, 'pending')

    def test_biller_cannot_access_doctor_billing_stub(self):
        self.client.force_login(self.biller_user)
        response = self.client.get(reverse('doctor:billing'))
        self.assertRedirects(response, reverse('billing:bill_list'), fetch_redirect_response=False)

    def test_doctor_and_biller_main_pages_render_without_error(self):
        urls = [
            reverse('doctor:dashboard'),
            reverse('appointment:manage_appointments'),
            reverse('billing:bill_list'),
            reverse('reports_archive:export_data'),
        ]

        self.client.force_login(self.owner_user)
        for url in urls:
            with self.subTest(role='doctor', url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)

        self.client.force_login(self.biller_user)
        for url in (
            reverse('appointment:manage_appointments'),
            reverse('billing:bill_list'),
        ):
            with self.subTest(role='biller', url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)

        for url in (
            reverse('doctor:dashboard'),
            reverse('reports_archive:export_data'),
        ):
            with self.subTest(role='biller_redirect', url=url):
                response = self.client.get(url, follow=True)
                self.assertEqual(response.status_code, 200)


from django.test import override_settings

@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class CaseFileTests(TestCase):
    def setUp(self):
        from datetime import date, time
        from clinic.models import ClinicSettings
        from appointment.models import Appointment, Prescription, PrescriptionItem, Visit
        from doctor.models import CaseFilePage
        from medicine.models import Medicine, MedicineVariant

        ClinicSettings.objects.create()
        self.doctor_user = User.objects.create_user(username='cf_doctor', password='password123')
        self.doctor = InnerMember.objects.create(user=self.doctor_user, role='doctor', is_owner=True)
        self.biller_user = User.objects.create_user(username='cf_biller', password='password123')
        InnerMember.objects.create(user=self.biller_user, role='biller')

        p1_user = User.objects.create_user(username='cf_patient_1', first_name='Asha', last_name='Rao')
        self.patient1 = Patient.objects.get(user=p1_user)
        self.patient1.case_no = 'CF-001'
        self.patient1.save(update_fields=['case_no'])

        p2_user = User.objects.create_user(username='cf_patient_2', first_name='Vikram', last_name='Mehta')
        self.patient2 = Patient.objects.get(user=p2_user)
        self.patient2.case_no = 'CF-002'
        self.patient2.save(update_fields=['case_no'])

        med = Medicine.objects.create(name='Ashwagandha', short_name='ASH')
        variant = MedicineVariant.objects.create(medicine=med, power='500 mg', cost_price=10, selling_price=20)

        def make_completed_visit(patient, appt_date, slot):
            appt = Appointment.objects.create(
                patient=patient,
                doctor=self.doctor,
                appointment_date=appt_date,
                time_slot=slot,
                status='completed',
            )
            visit = Visit.objects.create(
                patient=patient,
                doctor=self.doctor,
                appointment=appt,
                visted_status='completed',
            )
            rx = Prescription.objects.create(visit=visit)
            PrescriptionItem.objects.create(
                prescription=rx,
                medicine_variant=variant,
                dosage='1-0-1-0 (after_food)',
                sevan_kaal='after_food',
                days=5,
            )
            return visit

        self.v1_old = make_completed_visit(self.patient1, date(2026, 1, 10), time(10, 0))
        self.v1_new = make_completed_visit(self.patient1, date(2026, 1, 20), time(11, 0))
        self.v2_other = make_completed_visit(self.patient2, date(2026, 1, 15), time(9, 30))
        self.CaseFilePage = CaseFilePage

    def test_box_clinical_rows_and_prescribed_quantity_in_all_views(self):
        from datetime import date
        from doctor.hashid import encode_id

        visit = self.v1_old
        visit.symptoms = 'Pain & "stiffness"'
        visit.diagnosis = 'Joint pain'
        visit.next_visit_date = date(2026, 12, 28)
        visit.save()
        rx = visit.prescription
        rx.pathya = 'Warm water'
        rx.apathya = 'Cold drinks'
        rx.vihar = 'Walk'
        rx.save()
        rx.items.update(quantity=2, pack_size=250, pack_unit='ml')
        page = self.patient1.case_file_pages.create(page_number=1)
        page.entries.create(visit=visit)
        self.client.force_login(self.doctor_user)
        hid = encode_id(self.patient1.pk)
        for view, args in [('builder', [hid]), ('print_page', [hid, 1]), ('print_all', [hid])]:
            with self.subTest(view=view):
                response = self.client.get(reverse('case_files:' + view, args=args))
                self.assertContains(response, 'title="Pain &amp; &quot;stiffness&quot;"')
                self.assertContains(response, '<strong>Diagnosis:</strong> Joint pain')
                self.assertContains(response, 'Take: Warm water · Avoid: Cold drinks · Lifestyle: Walk')
                self.assertContains(response, '<strong>Next visit:</strong> 28 Dec 2026')
                self.assertContains(response, '<td>2 × 250 ml</td>')

    def test_box_optional_fields_and_mixed_quantities(self):
        from django.template.loader import render_to_string
        from doctor.case_file_views import _serialize_visit_for_case_file

        visit = self.v1_old
        item = visit.prescription.items.get()
        visit.prescription.items.update(quantity=None)

        def render_box():
            return render_to_string('doctor/partials/case_file_box.html', {
                'box': _serialize_visit_for_case_file(visit, 1),
            })

        html = render_box()
        for element in ('cf-box-summary', 'cf-box-followup', '<th>Qty</th>'):
            self.assertNotIn(element, html)
        visit.symptoms = 'Cough'
        item.pk = None
        item.quantity = 14
        item.pack_unit = 'tab'
        item.pack_size = 1
        type(item).objects.bulk_create([item])
        html = render_box()
        self.assertIn('<strong>Symptoms:</strong> Cough', html)
        self.assertNotIn('Diagnosis:', html)
        self.assertIn('<th>Qty</th>', html)
        self.assertIn('<td>14 tab</td>', html)
        self.assertIn('<td></td>', html)

    def test_biller_gets_403_on_case_files_and_doctor_gets_200(self):
        from doctor import hashid

        list_url = reverse('case_files:list')
        builder_url = reverse('case_files:builder', args=[hashid.encode_id(self.patient1.id)])
        save_url = reverse('case_files:save', args=[hashid.encode_id(self.patient1.id)])

        self.client.force_login(self.biller_user)
        self.assertEqual(self.client.get(list_url).status_code, 403)
        self.assertEqual(self.client.get(builder_url).status_code, 403)
        self.assertEqual(
            self.client.post(save_url, data='{"page_number": 1, "visit_ids": []}', content_type='application/json').status_code,
            403,
        )

        self.client.force_login(self.doctor_user)
        self.assertEqual(self.client.get(list_url).status_code, 200)
        builder_resp = self.client.get(builder_url)
        self.assertEqual(builder_resp.status_code, 200)
        self.assertNotContains(builder_resp, 'id="cfBox')
        summary_url = reverse('case_files:visits', args=[hashid.encode_id(self.patient1.id)])
        visits = self.client.get(summary_url).json()['visits']
        self.assertEqual(visits[0]['visit_no'], 2)
        self.assertNotIn('symptoms', visits[0])
        self.assertNotIn('advice', visits[0])
        self.assertIsInstance(visits[0]['medicines'][0], str)
        visit_ids_newest_first = [v['id'] for v in visits]
        self.assertEqual(visit_ids_newest_first, [self.v1_new.id, self.v1_old.id])

    def test_builder_endpoint_returns_visits_stats_and_front_back_sheet_tabs(self):
        from django.utils import timezone
        from doctor.hashid import encode_id

        front = self.patient1.case_file_pages.create(
            page_number=1, sheet_number=1, side='front',
        )
        back = self.patient1.case_file_pages.create(
            page_number=2, sheet_number=1, side='back',
        )
        front.entries.create(visit=self.v1_old, printed_at=timezone.now())
        back.entries.create(visit=self.v1_new)
        self.client.force_login(self.doctor_user)

        hid = encode_id(self.patient1.pk)
        builder = self.client.get(reverse('case_files:builder', args=[hid]))
        self.assertEqual(builder.status_code, 200)
        self.assertEqual(builder.context['visit_count'], 2)
        self.assertEqual(builder.context['printed_count'], 1)
        self.assertEqual(builder.context['not_printed_count'], 1)
        self.assertEqual(
            [(page['side'], page['side_label']) for page in builder.context['pages_json']],
            [('front', 'Sheet 1 · Front'), ('back', 'Sheet 1 · Back')],
        )
        for element_id in ('cfPatientStats', 'cfPageCount', 'cfPageTabs'):
            self.assertContains(builder, f'id="{element_id}"')

        data = self.client.get(reverse('case_files:visits', args=[hid]))
        self.assertEqual(data.status_code, 200)
        visits = data.json()['visits']
        self.assertEqual({visit['id'] for visit in visits}, {self.v1_old.pk, self.v1_new.pk})

    def test_builder_loads_only_active_boxes_and_checks_access(self):
        from doctor.hashid import encode_id
        hid = encode_id(self.patient1.pk)
        boxes = reverse('case_files:boxes', args=[hid])
        for number, visit in enumerate((self.v1_old, self.v1_new), 1):
            self.patient1.case_file_pages.create(page_number=number).entries.create(visit=visit)
        self.client.force_login(self.biller_user)
        self.assertEqual(self.client.get(boxes, {'ids': self.v1_old.pk}).status_code, 403)
        self.assertEqual(self.client.get(reverse('case_files:visits', args=[hid])).status_code, 403)
        self.client.force_login(self.doctor_user)
        builder = self.client.get(reverse('case_files:builder', args=[hid]))
        self.assertContains(builder, 'class="cf-box"', count=1)
        self.assertContains(builder, '10 Jan 2026 &middot; Visit 1')
        second = self.client.get(boxes, {'ids': self.v1_new.pk})
        self.assertContains(second, '20 Jan 2026 &middot; Visit 2')
        self.assertEqual(self.client.get(boxes, {'ids': self.v2_other.pk}).status_code, 404)

    def test_builder_and_boxes_load_without_or_with_printed_entries(self):
        from django.test import override_settings
        from django.utils import timezone
        from doctor.hashid import encode_id

        static_storage = {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}
        with override_settings(STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}, 'staticfiles': static_storage}):
            self.client.force_login(self.doctor_user)
            plain_hid = encode_id(self.patient1.pk)
            plain_builder = self.client.get(reverse('case_files:builder', args=[plain_hid]))
            self.assertEqual(plain_builder.status_code, 200)
            plain_boxes = self.client.get(reverse('case_files:boxes', args=[plain_hid]), {'ids': self.v1_old.pk})
            self.assertEqual(plain_boxes.status_code, 200)
            self.assertContains(plain_boxes, '10 Jan 2026 &middot; Visit 1')

            page = self.patient2.case_file_pages.create(page_number=1, printed_until_mm=151, letterhead_printed=True)
            page.entries.create(visit=self.v2_other, printed_at=timezone.now(), printed_top_mm=111, printed_bottom_mm=151)
            printed_hid = encode_id(self.patient2.pk)
            printed_builder = self.client.get(reverse('case_files:builder', args=[printed_hid]))
            self.assertEqual(printed_builder.status_code, 200)
            printed_boxes = self.client.get(reverse('case_files:boxes', args=[printed_hid]), {'ids': self.v2_other.pk})
            self.assertEqual(printed_boxes.status_code, 200)
            self.assertContains(printed_boxes, 'Visit 1')

    def test_print_new_preview_uses_last_printed_visit_and_hides_existing_footer(self):
        from django.test import override_settings
        from django.utils import timezone
        from doctor.hashid import encode_id

        page = self.patient1.case_file_pages.create(page_number=1, printed_until_mm=151, letterhead_printed=True)
        page.entries.create(visit=self.v1_old, printed_at=timezone.now(), printed_top_mm=111, printed_bottom_mm=151)
        page.entries.create(visit=self.v1_new)
        self.client.force_login(self.doctor_user)
        self.client.cookies[f'clinic_paper_{self.doctor_user.pk}'] = 'case_file'
        storage = {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}
        with override_settings(STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}, 'staticfiles': storage}):
            response = self.client.get(reverse('case_files:print_page', args=[encode_id(self.patient1.pk), 1]), {'mode': 'new'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-printed-label="10 Jan · Visit 1"')
        self.assertContains(response, 'cf-page-label is-printed')
        self.assertContains(response, 'Print new entries')
        self.assertContains(response, f'class="cf-print-entry" data-visit-id="{self.v1_new.pk}"')

    def test_auto_arrange_cannot_replace_changed_page(self):
        self.client.force_login(self.doctor_user)
        page = self.patient1.case_file_pages.create(page_number=1)
        page.entries.create(visit=self.v1_old)
        response = self.save_case_page(1, [self.v1_new], expected_ids=[])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(page.entries.get().visit_id, self.v1_old.pk)

    def test_one_visit_only_on_one_page_and_oldest_first_entry_ordering(self):
        import json
        from doctor import hashid

        save_url = reverse('case_files:save', args=[hashid.encode_id(self.patient1.id)])
        self.client.force_login(self.doctor_user)

        resp1 = self.client.post(
            save_url,
            data=json.dumps({'page_number': 1, 'visit_ids': [self.v1_new.id, self.v1_old.id]}),
            content_type='application/json',
        )
        self.assertEqual(resp1.status_code, 200)
        page1 = self.CaseFilePage.objects.get(patient=self.patient1, page_number=1)
        self.assertEqual(list(page1.entries.values_list('visit_id', flat=True)), [self.v1_old.id, self.v1_new.id])

        resp2 = self.client.post(
            save_url,
            data=json.dumps({'page_number': 2, 'visit_ids': [self.v1_old.id]}),
            content_type='application/json',
        )
        self.assertEqual(resp2.status_code, 400)
        self.assertTrue(self.CaseFilePage.objects.filter(patient=self.patient1, page_number=2, side='back').exists())

    def test_page_numbering_per_patient_and_empty_page_deleted(self):
        import json
        from doctor import hashid

        save_p1 = reverse('case_files:save', args=[hashid.encode_id(self.patient1.id)])
        save_p2 = reverse('case_files:save', args=[hashid.encode_id(self.patient2.id)])
        self.client.force_login(self.doctor_user)

        r1 = self.client.post(save_p1, data=json.dumps({'page_number': 'new', 'visit_ids': [self.v1_old.id]}), content_type='application/json')
        r2 = self.client.post(save_p1, data=json.dumps({'page_number': 'new', 'visit_ids': [self.v1_new.id]}), content_type='application/json')
        r3 = self.client.post(save_p2, data=json.dumps({'page_number': 'new', 'visit_ids': [self.v2_other.id]}), content_type='application/json')

        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(list(self.CaseFilePage.objects.filter(patient=self.patient1).values_list('page_number', flat=True)), [1, 2, 3, 4])
        self.assertEqual(list(self.CaseFilePage.objects.filter(patient=self.patient2).values_list('page_number', flat=True)), [1, 2])

        r_del = self.client.post(save_p1, data=json.dumps({'page_number': 2, 'visit_ids': []}), content_type='application/json')
        self.assertEqual(r_del.status_code, 200)
        self.assertFalse(r_del.json()['deleted'])
        self.assertEqual(list(self.CaseFilePage.objects.filter(patient=self.patient1).values_list('page_number', flat=True)), [1, 2, 3, 4])

    def test_other_patients_visit_rejected(self):
        import json
        from doctor import hashid

        save_p1 = reverse('case_files:save', args=[hashid.encode_id(self.patient1.id)])
        self.client.force_login(self.doctor_user)

        resp = self.client.post(
            save_p1,
            data=json.dumps({'page_number': 1, 'visit_ids': [self.v2_other.id]}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self.CaseFilePage.objects.filter(patient=self.patient1).exists())

    def test_print_permissions_labels_and_cover(self):
        from doctor.hashid import encode_id

        hid = encode_id(self.patient1.pk)
        for number, visit in enumerate([self.v1_old, self.v1_new], 1):
            page = self.patient1.case_file_pages.create(page_number=number)
            page.entries.create(visit=visit)
        self.v1_new.weight_kg = 40
        self.v1_new.save(update_fields=['weight_kg'])
        single = reverse('case_files:print_page', args=[hid, 2])
        whole = reverse('case_files:print_all', args=[hid])
        self.client.force_login(self.biller_user)
        for url in (single, whole):
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url).status_code, 403)

        self.client.force_login(self.doctor_user)
        response = self.client.get(single)
        self.assertContains(response, 'Case File CF-001 · Page 2 of 2')
        self.assertContains(response, '40 kg')
        self.assertNotContains(response, 'Page 1 of 2')
        self.assertTemplateUsed(response, 'doctor/partials/case_file_box.html')
        self.assertEqual(self.client.get(reverse('case_files:print_page', args=[hid, 3])).status_code, 404)
        response = self.client.get(whole)
        self.assertContains(response, '<title>CaseFile_CF-001_Asha Rao</title>')
        self.assertNotContains(response, ">None<")
        self.assertNotContains(response, 'cf-cover')
        self.assertNotContains(response, '<th>Visit date</th>')
        self.assertContains(response, 'Page 1 of 2')
        self.assertContains(response, 'Page 2 of 2')
        self.assertLess(response.content.index(b'10 Jan 2026'), response.content.index(b'20 Jan 2026'))
        self.assertFalse(self.patient1.case_file_pages.filter(last_printed_at__isnull=False).exists())
        self.assertEqual(self.client.post(single, {'positions': '[{"id": %d, "page": 2, "top": 111, "bottom": 151}]' % self.v1_new.pk}).json()['numbers'], [2])
        self.assertIsNone(self.patient1.case_file_pages.first().last_printed_at)
        self.assertIsNotNone(self.patient1.case_file_pages.last().last_printed_at)
        self.assertEqual(self.client.post(whole, {'positions': '[{"id": %d, "page": 1, "top": 111, "bottom": 151}, {"id": %d, "page": 2, "top": 111, "bottom": 151}]' % (self.v1_old.pk, self.v1_new.pk)}).json()['numbers'], [1, 2])
        self.assertFalse(self.patient1.case_file_pages.filter(last_printed_at__isnull=True).exists())

    def test_print_badge_changes_only_when_page_entries_change(self):
        import json
        from doctor.hashid import encode_id

        hid = encode_id(self.patient1.pk)
        self.client.force_login(self.doctor_user)
        page = self.patient1.case_file_pages.create(page_number=1)
        page.entries.create(visit=self.v1_old)
        printed = self.client.post(reverse('case_files:print_page', args=[hid, 1]), {'positions': '[{"id": %d, "top": 111, "bottom": 151}]' % self.v1_old.pk}).json()
        entry = page.entries.get(visit=self.v1_old)
        page.refresh_from_db()
        self.assertIsNotNone(entry.printed_at)
        self.assertEqual((entry.printed_top_mm, entry.printed_bottom_mm), (127.0, 167.0))
        self.assertEqual(page.printed_until_mm, 167.0)
        url = reverse('case_files:save', args=[hid])
        for ids, expected in [([self.v1_old.pk], printed['badge']),
                              ([self.v1_old.pk, self.v1_new.pk], 'Changed after printing – reprint page')]:
            response = self.client.post(url, json.dumps({'page_number': 1, 'visit_ids': ids}),
                                        content_type='application/json')
            self.assertTrue(response.json().get('success'), response.json())
            self.assertEqual(response.json()['pages'][0]['badge'], expected)
        unlocked = self.client.post(reverse('case_files:unlock', args=[hid, 1]))
        self.assertEqual(unlocked.status_code, 200)
        entry.refresh_from_db()
        page.refresh_from_db()
        self.assertIsNone(entry.printed_at)
        self.assertIsNone(page.printed_until_mm)

    def save_case_page(self, number, visits, **extra):
        from doctor.hashid import encode_id

        self.client.force_login(self.doctor_user)
        return self.client.post(
            reverse('case_files:save', args=[encode_id(self.patient1.pk)]),
            {'page_number': number, 'visit_ids': [v.pk for v in visits], **extra},
            content_type='application/json',
        )

    def test_remove_from_printed_page_preserves_retained_entry(self):
        from django.utils import timezone

        page = self.patient1.case_file_pages.create(page_number=1)
        retained = page.entries.create(visit=self.v1_old)
        page.entries.create(visit=self.v1_new)
        page.last_printed_at = timezone.now()
        page.save(update_fields=['last_printed_at'])
        retained.printed_at = page.last_printed_at
        retained.save(update_fields=['printed_at'])
        result = self.save_case_page(1, [self.v1_old])
        self.assertEqual(result.status_code, 200)
        self.assertEqual(page.entries.get().pk, retained.pk)
        from doctor.hashid import encode_id
        self.client.post(reverse('case_files:unlock', args=[encode_id(self.patient1.pk), 1]))
        result = self.save_case_page(1, [self.v1_old])
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.save_case_page(2, [self.v1_new]).status_code, 200)

    def test_print_new_entries_moves_overflow_and_preserves_printed_positions(self):
        import json
        from django.utils import timezone
        from doctor.hashid import encode_id

        page = self.patient1.case_file_pages.create(page_number=1, printed_until_mm=227.0, letterhead_printed=True)
        old = page.entries.create(visit=self.v1_old, printed_at=timezone.now(), printed_top_mm=127.0, printed_bottom_mm=227.0)
        new = page.entries.create(visit=self.v1_new)
        self.client.force_login(self.doctor_user)
        response = self.client.post(
            reverse('case_files:print_page', args=[encode_id(self.patient1.pk), 1]),
            {'mode': 'new', 'positions': json.dumps([
                {'id': self.v1_old.pk, 'page': 1, 'top': 127.0, 'bottom': 227.0},
                {'id': self.v1_new.pk, 'page': 2, 'top': 127.0, 'bottom': 187.0},
            ])},
        )
        self.assertEqual(response.status_code, 200, response.content)
        old.refresh_from_db()
        new.refresh_from_db()
        self.assertEqual((old.printed_top_mm, old.printed_bottom_mm), (127.0, 227.0))
        self.assertEqual((new.page.page_number, new.printed_top_mm, new.printed_bottom_mm), (2, 12.0, 72.0))
        self.assertEqual(self.patient1.case_file_pages.get(page_number=2).printed_until_mm, 72.0)

    def test_printed_order_uses_saved_paper_position_before_newer_visit_order(self):
        from datetime import date, time
        from django.utils import timezone
        from doctor.case_file_views import _case_visits

        # Visit 4 is dated later than Visit 3, but was printed at the top first.
        visit3 = self.v1_old
        visit3.appointment.appointment_date = date(2026, 1, 5)
        visit3.appointment.save(update_fields=['appointment_date'])
        visit4 = self.v1_new
        visit4.appointment.appointment_date = date(2026, 1, 30)
        visit4.appointment.save(update_fields=['appointment_date'])
        page = self.patient1.case_file_pages.create(page_number=1)
        page.entries.create(visit=visit4, printed_at=timezone.now(), printed_top_mm=111, printed_bottom_mm=151)
        page.entries.create(visit=visit3)

        ordered = _case_visits(self.patient1, [visit3.pk, visit4.pk])
        self.assertEqual([box['id'] for box in ordered], [visit4.pk, visit3.pk])

        # Printing the older visit later preserves the first paper position.
        page.entries.filter(visit=visit3).update(printed_at=timezone.now(), printed_top_mm=160, printed_bottom_mm=200)
        ordered = _case_visits(self.patient1, [visit3.pk, visit4.pk])
        self.assertEqual([box['id'] for box in ordered], [visit4.pk, visit3.pk])

    def test_move_to_new_page_then_existing_page_keeps_numbers(self):
        from django.utils import timezone

        source = self.patient1.case_file_pages.create(page_number=1)
        source.entries.create(visit=self.v1_old)
        entry = source.entries.create(visit=self.v1_new)
        source.last_printed_at = timezone.now()
        source.save(update_fields=['last_printed_at'])
        entry.printed_at = source.last_printed_at
        entry.save(update_fields=['printed_at'])
        result = self.save_case_page('new', [self.v1_new], move_from=1, move_visit_id=self.v1_new.pk, used_fraction=0.5)
        self.assertEqual(result.status_code, 400)
        from doctor.hashid import encode_id
        self.client.post(reverse('case_files:unlock', args=[encode_id(self.patient1.pk), 1]))
        result = self.save_case_page('new', [self.v1_new], move_from=1, move_visit_id=self.v1_new.pk, used_fraction=0.5)
        self.assertEqual(result.status_code, 200)
        entry.refresh_from_db()
        self.assertEqual(entry.page.page_number, 2)
        result = self.save_case_page(2, [self.v1_new, self.v1_old], move_from=1, move_visit_id=self.v1_old.pk, used_fraction=1)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(self.patient1.case_file_pages.filter(page_number=2, side='front').exists())
        self.assertEqual(entry.page.entries.count(), 2)

    def test_conflict_names_other_page_without_removing_any_entries(self):
        first = self.patient1.case_file_pages.create(page_number=1)
        other = self.patient1.case_file_pages.create(page_number=3)
        first.entries.create(visit=self.v1_old)
        other.entries.create(visit=self.v1_new)
        result = self.save_case_page(1, [self.v1_new])
        self.assertEqual(result.status_code, 400)
        self.assertIn('Page 3', result.json()['error'])
        self.assertEqual(first.entries.get().visit_id, self.v1_old.pk)
        self.assertEqual(other.entries.get().visit_id, self.v1_new.pk)

    def test_overflow_blocks_save_and_move(self):
        page = self.patient1.case_file_pages.create(page_number=1)
        page.entries.create(visit=self.v1_old)
        result = self.save_case_page(1, [self.v1_old, self.v1_new], used_fraction=1.1)
        self.assertEqual(result.status_code, 400)
        result = self.save_case_page('new', [self.v1_old], move_from=1, move_visit_id=self.v1_old.pk, used_fraction=1.01)
        self.assertEqual(result.status_code, 400)
        self.assertEqual(result.json()['error'], 'Not enough space on Page 2')
        self.assertEqual(self.patient1.case_file_pages.count(), 1)
        self.assertEqual(page.entries.get().visit_id, self.v1_old.pk)


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class CaseFileLayoutConsistencyTests(TestCase):
    def setUp(self):
        from datetime import date, time
        from appointment.models import Appointment, Prescription, Visit
        from doctor.hashid import encode_id

        self.client = Client()
        self.doctor_user = User.objects.create_user(
            username='layout_doc', password='pw', first_name='Doc', last_name='Layout',
        )
        InnerMember.objects.create(user=self.doctor_user, role='doctor', is_owner=True)
        self.client.force_login(self.doctor_user)

        self.patient_user = User.objects.create_user(
            username='layout_pat', password='pw', first_name='Pat', last_name='Layout',
        )
        self.patient = Patient.objects.get(user=self.patient_user)
        self.hid = encode_id(self.patient.pk)

        def make_visit(day, hour):
            appt = Appointment.objects.create(
                patient=self.patient,
                appointment_date=date(2026, 12, day),
                time_slot=time(hour, 0),
                status='completed',
            )
            visit = Visit.objects.create(
                appointment=appt,
                patient=self.patient,
                visted_status='completed',
            )
            Prescription.objects.create(visit=visit)
            return visit

        self.v1 = make_visit(1, 10)
        self.v2 = make_visit(2, 10)
        self.v3 = make_visit(3, 10)

    def test_old_pages_migrate_to_preserved_fronts_and_blank_backs(self):
        from types import SimpleNamespace
        from importlib import import_module
        from django.apps import apps
        from django.db import connection

        expand_existing_pages = import_module(
            'doctor.migrations.0022_expand_case_file_pages_to_sides'
        ).expand_existing_pages
        self.patient.case_file_pages.all().delete()
        now = timezone.now()
        front1 = self.patient.case_file_pages.create(
            page_number=1, is_legacy=True, created_by=self.doctor_user,
            last_printed_at=now, printed_until_mm=180, letterhead_printed=True,
        )
        front1.entries.create(
            visit=self.v1, printed_at=now, printed_top_mm=127, printed_bottom_mm=180,
            measured_height_mm=53,
        )
        front2 = self.patient.case_file_pages.create(page_number=2, is_legacy=True, created_by=self.doctor_user)
        front2.entries.create(visit=self.v2)

        expand_existing_pages(apps, SimpleNamespace(connection=connection))

        pages = list(self.patient.case_file_pages.order_by('page_number'))
        self.assertEqual([(p.page_number, p.sheet_number, p.side, p.is_legacy) for p in pages], [
            (1, 1, 'front', False), (2, 1, 'back', False),
            (3, 2, 'front', False), (4, 2, 'back', False),
        ])
        self.assertFalse(pages[1].entries.exists())
        pages[0].refresh_from_db()
        entry = pages[0].entries.get()
        self.assertEqual((pages[0].printed_until_mm, entry.printed_top_mm, entry.printed_bottom_mm), (180, 127, 180))

    def test_auto_arrange_side_progression_is_front_then_back_then_next_front(self):
        from doctor.case_file_layout import next_page_spec

        front = self.patient.case_file_pages.create(page_number=1, sheet_number=1, side='front')
        back = self.patient.case_file_pages.create(page_number=2, sheet_number=1, side='back')
        self.assertEqual(next_page_spec([front]), (2, 1, 'back'))
        self.assertEqual(next_page_spec([front, back]), (3, 2, 'front'))

    def test_unprinted_visit_can_move_from_front_to_its_back(self):
        import json

        front = self.patient.case_file_pages.create(page_number=1, sheet_number=1, side='front')
        back = self.patient.case_file_pages.create(page_number=2, sheet_number=1, side='back')
        front.entries.create(visit=self.v1)
        response = self.client.post(
            reverse('case_files:save', args=[self.hid]),
            data=json.dumps({
                'page_number': 2, 'visit_ids': [self.v1.pk], 'used_fraction': 0.5,
                'move_from': 1, 'move_visit_id': self.v1.pk,
            }),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200, response.json())
        self.assertEqual(back.entries.get().visit_id, self.v1.pk)
        self.assertTrue(self.patient.case_file_pages.filter(page_number=1, side='front').exists())

    def test_print_new_on_back_overlays_one_page_and_uses_flip_setting(self):
        now = timezone.now()
        front = self.patient.case_file_pages.create(
            page_number=1, sheet_number=1, side='front',
            last_printed_at=now, letterhead_printed=True,
        )
        back = self.patient.case_file_pages.create(page_number=2, sheet_number=1, side='back')
        back.entries.create(
            visit=self.v1, printed_at=now, printed_top_mm=12, printed_bottom_mm=52,
            measured_height_mm=40,
        )
        back.entries.create(visit=self.v2, measured_height_mm=50)
        back.printed_until_mm = 52
        back.save(update_fields=['printed_until_mm'])
        self.client.cookies[f'clinic_cf_back_flip_{self.doctor_user.pk}'] = 'up-bottom'
        self.client.cookies[f'clinic_print_back_offset_x_{self.doctor_user.pk}'] = '1.5'
        self.client.cookies[f'clinic_print_back_offset_y_{self.doctor_user.pk}'] = '-2'

        response = self.client.get(reverse('case_files:print_page', args=[self.hid, 2]) + '?mode=new')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['sheet_items']), 1)
        self.assertEqual(response.content.decode().count('<section class="cf-a4-sheet'), 1)
        boxes = response.context['sheet_items'][0]['boxes']
        self.assertEqual([box['id'] for box in boxes], [self.v1.pk, self.v2.pk])
        self.assertEqual(boxes[1]['computed_top_mm'], 55)
        self.assertContains(response, 'Flip sheet 1 and put it back – printed side up, bottom edge first.')
        self.assertContains(response, 'class="cf-print-entry is-printed"')
        self.assertContains(response, '--print-offset-x: 1.5mm; --print-offset-y: -2mm;')
        self.assertContains(response, 'cf-back-sheet')

    def test_back_print_is_blocked_until_front_is_printed(self):
        back = self.patient.case_file_pages.create(page_number=2, sheet_number=1, side='back')
        back.entries.create(visit=self.v1, measured_height_mm=40)
        response = self.client.get(reverse('case_files:print_page', args=[self.hid, 2]) + '?mode=new')
        self.assertEqual(response.status_code, 400)
        self.assertIn('Print Sheet 1 · Front before its back side.', response.content.decode())

    def _create_partial_page(self, h1, h2, h3, shifted_gap=False):
        from doctor.case_file_layout import BODY_TOP_MM, ENTRY_GAP_MM

        now = timezone.now()
        page = self.patient.case_file_pages.create(
            page_number=1,
            created_by=self.doctor_user,
            last_printed_at=now,
            letterhead_printed=True,
        )
        gap = 21.0 if shifted_gap else ENTRY_GAP_MM
        top1 = BODY_TOP_MM
        bot1 = top1 + h1
        top2 = bot1 + gap
        bot2 = top2 + h2
        e1 = page.entries.create(
            visit=self.v1, printed_at=now,
            printed_top_mm=top1, printed_bottom_mm=bot1, measured_height_mm=h1,
        )
        e2 = page.entries.create(
            visit=self.v2, printed_at=now + timezone.timedelta(minutes=5),
            printed_top_mm=top2, printed_bottom_mm=bot2, measured_height_mm=h2,
        )
        e3 = page.entries.create(visit=self.v3, measured_height_mm=h3)
        page.printed_until_mm = bot2
        page.save(update_fields=['printed_until_mm'])
        return page, e1, e2, e3

    def test_builder_and_print_agree_on_fits_and_overflow(self):
        # Case A: fits (46 + 3 + 52.5 + 3 + 31.8 = 136.3 <= 143 + 1)
        page, _, _, _ = self._create_partial_page(46.0, 52.5, 31.8)
        builder = self.client.get(reverse('case_files:builder', args=[self.hid]))
        printer = self.client.get(reverse('case_files:print_page', args=[self.hid, 1]) + '?mode=new')
        self.assertTrue(builder.context['pages_data'][0]['layout']['fits'])
        self.assertTrue(printer.context['fits_on_page'])
        self.assertEqual(
            builder.context['pages_data'][0]['layout']['fits'],
            printer.context['fits_on_page'],
        )
        self.assertEqual(
            builder.context['pages_data'][0]['layout']['printed_until_mm'],
            printer.context['layout_data']['printed_until_mm'],
        )

        # Case B: overflows (46 + 3 + 52.5 + 3 + 45 = 149.5 > 143 + 1)
        page.entries.filter(visit=self.v3).update(measured_height_mm=45.0)
        builder = self.client.get(reverse('case_files:builder', args=[self.hid]))
        printer = self.client.get(reverse('case_files:print_page', args=[self.hid, 1]) + '?mode=new')
        self.assertFalse(builder.context['pages_data'][0]['layout']['fits'])
        self.assertFalse(printer.context['fits_on_page'])

    def test_fits_renders_one_page_and_new_entry_at_printed_until_plus_gap(self):
        from doctor.case_file_layout import ENTRY_GAP_MM, layout_page

        page, _, e2, e3 = self._create_partial_page(46.0, 52.5, 31.8)
        layout = layout_page(page)
        expected_top = layout.printed_until_mm + ENTRY_GAP_MM
        by_id = layout.by_visit_id()
        self.assertAlmostEqual(by_id[self.v3.pk].top_mm, expected_top, places=3)

        response = self.client.get(reverse('case_files:print_page', args=[self.hid, 1]) + '?mode=new')
        self.assertEqual(response.status_code, 200)
        sheets = list(response.context['sheets'])
        self.assertEqual(len(sheets), 1)
        self.assertFalse(response.context['is_new_sheet'])
        self.assertEqual(sheets[0][0], 1)
        v3_box = next(b for b in sheets[0][1] if b['id'] == self.v3.pk)
        self.assertAlmostEqual(v3_box['computed_top_mm'], expected_top, places=3)
        self.assertContains(response, 'cf-letterhead is-printed')
        self.assertContains(response, 'cf-page-label is-printed')
        self.assertContains(response, 'cf-print-entry is-printed')

    def test_overflow_renders_only_one_new_page(self):
        self._create_partial_page(46.0, 52.5, 45.0)
        response = self.client.get(reverse('case_files:print_page', args=[self.hid, 1]) + '?mode=new')
        self.assertEqual(response.status_code, 200)
        sheets = list(response.context['sheets'])
        self.assertEqual(len(sheets), 1)
        self.assertTrue(response.context['is_new_sheet'])
        self.assertEqual(sheets[0][0], 2)
        self.assertEqual([b['id'] for b in sheets[0][1]], [self.v3.pk])
        self.assertContains(response, 'cf-new-sheet')
        self.assertNotContains(response, 'cf-print-entry is-printed')

    def test_unlock_clears_printed_positions(self):
        page, e1, e2, _ = self._create_partial_page(46.0, 52.5, 31.8)
        e1.position = 2
        e1.save(update_fields=['position'])
        e2.position = 1
        e2.save(update_fields=['position'])
        res = self.client.post(reverse('case_files:unlock', args=[self.hid, 1]))
        self.assertEqual(res.status_code, 200)
        page.refresh_from_db()
        e1.refresh_from_db()
        e2.refresh_from_db()
        self.assertIsNone(page.printed_until_mm)
        self.assertIsNone(page.last_printed_at)
        self.assertFalse(page.letterhead_printed)
        for entry in (e1, e2):
            self.assertIsNone(entry.printed_at)
            self.assertIsNone(entry.printed_top_mm)
            self.assertIsNone(entry.printed_bottom_mm)
            self.assertIsNone(entry.measured_height_mm)
            self.assertIsNone(entry.position)

    def test_unlock_and_save_keeps_builder_and_print_order_identical(self):
        import json
        from doctor.case_file_layout import BODY_TOP_MM

        now = timezone.now()
        page = self.patient.case_file_pages.create(
            page_number=1, created_by=self.doctor_user, last_printed_at=now, letterhead_printed=True,
        )
        # Simulate entries originally added/printed in reverse visit order (v3, v2, v1)
        page.entries.create(
            visit=self.v3, printed_at=now,
            printed_top_mm=BODY_TOP_MM, printed_bottom_mm=BODY_TOP_MM + 30.0,
            measured_height_mm=30.0, position=0,
        )
        page.entries.create(
            visit=self.v2, printed_at=now,
            printed_top_mm=BODY_TOP_MM + 33.0, printed_bottom_mm=BODY_TOP_MM + 63.0,
            measured_height_mm=30.0, position=1,
        )
        page.entries.create(
            visit=self.v1, printed_at=now,
            printed_top_mm=BODY_TOP_MM + 66.0, printed_bottom_mm=BODY_TOP_MM + 96.0,
            measured_height_mm=30.0, position=2,
        )

        # Unlock page, then save in builder order (v1, v2, v3)
        unlock_res = self.client.post(reverse('case_files:unlock', args=[self.hid, 1]))
        self.assertEqual(unlock_res.status_code, 200)
        save_res = self.client.post(
            reverse('case_files:save', args=[self.hid]),
            data=json.dumps({
                'page_number': 1,
                'visit_ids': [self.v1.pk, self.v2.pk, self.v3.pk],
                'used_fraction': 0.7,
            }),
            content_type='application/json',
        )
        self.assertEqual(save_res.status_code, 200)

        builder = self.client.get(reverse('case_files:builder', args=[self.hid]))
        printer = self.client.get(reverse('case_files:print_page', args=[self.hid, 1]))
        builder_ids = builder.context['pages_data'][0]['visit_ids']
        initial_box_ids = [b['id'] for b in builder.context['initial_boxes']]
        print_ids = [b['id'] for b in list(printer.context['sheets'])[0][1]]
        expected = [self.v1.pk, self.v2.pk, self.v3.pk]
        self.assertEqual(builder_ids, expected)
        self.assertEqual(initial_box_ids, expected)
        self.assertEqual(print_ids, expected)

    def test_print_new_never_places_new_entry_above_printed(self):
        from doctor.case_file_layout import BODY_TOP_MM

        now = timezone.now()
        page = self.patient.case_file_pages.create(
            page_number=1, created_by=self.doctor_user, last_printed_at=now, letterhead_printed=True,
        )
        # v2 and v3 are printed; v1 (earlier date, position=0) is unprinted
        page.entries.create(
            visit=self.v2, printed_at=now,
            printed_top_mm=BODY_TOP_MM, printed_bottom_mm=BODY_TOP_MM + 40.0,
            measured_height_mm=40.0,
        )
        page.entries.create(
            visit=self.v3, printed_at=now,
            printed_top_mm=BODY_TOP_MM + 43.0, printed_bottom_mm=BODY_TOP_MM + 83.0,
            measured_height_mm=40.0,
        )
        page.entries.create(visit=self.v1, measured_height_mm=30.0, position=0)
        page.printed_until_mm = BODY_TOP_MM + 83.0
        page.save(update_fields=['printed_until_mm'])

        printer = self.client.get(reverse('case_files:print_page', args=[self.hid, 1]) + '?mode=new')
        self.assertEqual(printer.status_code, 200)
        boxes = list(printer.context['sheets'])[0][1]
        self.assertEqual([b['id'] for b in boxes], [self.v2.pk, self.v3.pk, self.v1.pk])
        self.assertGreater(boxes[2]['computed_top_mm'], boxes[1]['computed_bottom_mm'])

    def test_recompute_command_fixes_shifted_data(self):
        from io import StringIO
        from django.core.management import call_command
        from doctor.case_file_layout import BODY_TOP_MM, ENTRY_GAP_MM

        page, e1, e2, _ = self._create_partial_page(45.92, 52.54, 31.8, shifted_gap=True)
        # Before recompute: 21 mm gap between e1 and e2
        self.assertAlmostEqual(e2.printed_top_mm - e1.printed_bottom_mm, 21.0, places=2)

        call_command('recompute_case_file_positions', stdout=StringIO())

        page.refresh_from_db()
        e1.refresh_from_db()
        e2.refresh_from_db()
        self.assertAlmostEqual(e1.printed_top_mm, BODY_TOP_MM, places=2)
        self.assertAlmostEqual(e1.printed_bottom_mm, BODY_TOP_MM + 45.92, places=2)
        self.assertAlmostEqual(e2.printed_top_mm, e1.printed_bottom_mm + ENTRY_GAP_MM, places=2)
        self.assertAlmostEqual(e2.printed_bottom_mm, e2.printed_top_mm + 52.54, places=2)
        self.assertAlmostEqual(page.printed_until_mm, e2.printed_bottom_mm, places=2)

    def test_two_sided_numbering_and_back_limits_no_letterhead(self):
        import json
        from doctor.case_file_layout import (
            BACK_BODY_BOTTOM_MM, BACK_BODY_TOP_MM, BODY_BOTTOM_MM, BODY_TOP_MM, layout_page,
        )

        # Save pages 1..4 via builder save endpoint
        for num, visit in ((1, self.v1), (2, self.v2), (3, self.v3)):
            res = self.client.post(
                reverse('case_files:save', args=[self.hid]),
                data=json.dumps({'page_number': num, 'visit_ids': [visit.pk], 'used_fraction': 0.5}),
                content_type='application/json',
            )
            self.assertEqual(res.status_code, 200)

        pages = list(self.patient.case_file_pages.order_by('page_number'))
        self.assertEqual(
            [(p.page_number, p.sheet_number, p.side, p.side_label) for p in pages],
            [
                (1, 1, 'front', 'Sheet 1 · Front'),
                (2, 1, 'back', 'Sheet 1 · Back'),
                (3, 2, 'front', 'Sheet 2 · Front'),
                (4, 2, 'back', 'Sheet 2 · Back'),
            ],
        )

        # Back page uses 12-285 mm (273 mm height) vs front 127-270 mm (143 mm height)
        front_layout = layout_page(pages[0])
        back_layout = layout_page(pages[1])
        self.assertEqual((front_layout.body_top_mm, front_layout.body_bottom_mm), (BODY_TOP_MM, BODY_BOTTOM_MM))
        self.assertEqual((back_layout.body_top_mm, back_layout.body_bottom_mm), (BACK_BODY_TOP_MM, BACK_BODY_BOTTOM_MM))
        self.assertGreater(back_layout.body_height_mm, front_layout.body_height_mm)

        # Back print page has no letterhead and no front page-label footer (when back_footer is off)
        back_print = self.client.get(reverse('case_files:print_page', args=[self.hid, 2]))
        self.assertEqual(back_print.status_code, 200)
        self.assertContains(back_print, 'cf-back-sheet')
        self.assertNotContains(back_print, 'cf-letterhead')
        self.assertNotContains(back_print, 'cf-page-label')
        self.assertNotContains(back_print, 'cf-back-footer')

        # Full-file print renders pages in 1, 2, 3 order with duplex note
        full_print = self.client.get(reverse('case_files:print_all', args=[self.hid]))
        self.assertEqual(full_print.status_code, 200)
        self.assertEqual([s['number'] for s in full_print.context['sheet_items']], [1, 2, 3, 4])
        self.assertContains(full_print, 'Two-sided, flip on long edge')

    def test_saved_front_always_creates_its_empty_back(self):
        page, _ = self.patient.case_file_pages.get_or_create(
            page_number=1,
            defaults={'sheet_number': 1, 'side': 'front', 'created_by': self.doctor_user},
        )
        response = self.client.post(
            reverse('case_files:save', args=[self.hid]),
            data=json.dumps({'page_number': 1, 'visit_ids': [self.v1.pk], 'used_fraction': 0.5}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        back = self.patient.case_file_pages.get(page_number=2)
        self.assertEqual((page.sheet_number, page.side), (1, 'front'))
        self.assertEqual((back.sheet_number, back.side), (1, 'back'))
        self.assertFalse(back.entries.exists())

    def test_front_overflow_goes_to_same_sheet_back_and_back_overflow_goes_to_next_sheet_front(self):
        import json
        from doctor.case_file_layout import BACK_BODY_TOP_MM, BODY_TOP_MM

        now = timezone.now()
        # 1) Front (page 1, sheet 1) overflows -> mode=new goes to Sheet 1 Back (page 2)
        p1 = self.patient.case_file_pages.create(
            page_number=1, sheet_number=1, side='front',
            created_by=self.doctor_user, last_printed_at=now, letterhead_printed=True,
        )
        p1.entries.create(
            visit=self.v1, printed_at=now,
            printed_top_mm=BODY_TOP_MM, printed_bottom_mm=BODY_TOP_MM + 110.0, measured_height_mm=110.0,
        )
        p1.entries.create(visit=self.v2, measured_height_mm=45.0)
        p1.printed_until_mm = BODY_TOP_MM + 110.0
        p1.save(update_fields=['printed_until_mm'])

        res_front = self.client.get(reverse('case_files:print_page', args=[self.hid, 1]) + '?mode=new')
        self.assertEqual(res_front.status_code, 200)
        self.assertTrue(res_front.context['is_new_sheet'])
        item1 = res_front.context['sheet_items'][0]
        self.assertEqual((item1['number'], item1['sheet_number'], item1['side']), (2, 1, 'back'))
        self.assertTrue(item1['is_back'])
        self.assertEqual(item1['boxes'][0]['computed_top_mm'], BACK_BODY_TOP_MM)

        # Persist the front overflow print -> creates page 2 (sheet 1, back)
        post_front = self.client.post(
            reverse('case_files:print_page', args=[self.hid, 1]),
            data={
                'mode': 'new',
                'heights': json.dumps({str(self.v1.pk): 110.0, str(self.v2.pk): 45.0}),
                'positions': json.dumps([
                    {'id': self.v1.pk, 'page': 1, 'top': BODY_TOP_MM, 'bottom': BODY_TOP_MM + 110.0},
                    {'id': self.v2.pk, 'page': 2, 'top': BACK_BODY_TOP_MM, 'bottom': BACK_BODY_TOP_MM + 45.0},
                ]),
            },
        )
        self.assertEqual(post_front.status_code, 200)
        p2 = self.patient.case_file_pages.get(page_number=2)
        self.assertEqual((p2.sheet_number, p2.side), (1, 'back'))

        # 2) Back (page 2, sheet 1) overflows -> mode=new goes to Sheet 2 Front (page 3)
        p2.entries.filter(visit=self.v2).update(
            printed_top_mm=BACK_BODY_TOP_MM, printed_bottom_mm=BACK_BODY_TOP_MM + 240.0, measured_height_mm=240.0,
        )
        p2.printed_until_mm = BACK_BODY_TOP_MM + 240.0
        p2.save(update_fields=['printed_until_mm'])
        p2.entries.create(visit=self.v3, measured_height_mm=40.0)

        res_back = self.client.get(reverse('case_files:print_page', args=[self.hid, 2]) + '?mode=new')
        self.assertEqual(res_back.status_code, 200)
        self.assertTrue(res_back.context['is_new_sheet'])
        item2 = res_back.context['sheet_items'][0]
        self.assertEqual((item2['number'], item2['sheet_number'], item2['side']), (3, 2, 'front'))
        self.assertFalse(item2['is_back'])
        self.assertEqual(item2['boxes'][0]['computed_top_mm'], BODY_TOP_MM)


class HelpTopicTests(TestCase):
    def setUp(self):
        from doctor.models import HelpTopic

        self.doctor_user = User.objects.create_user(username='help_doc', password='pw')
        InnerMember.objects.create(user=self.doctor_user, role='doctor', is_owner=True)
        self.biller_user = User.objects.create_user(username='help_biller', password='pw')
        InnerMember.objects.create(user=self.biller_user, role='biller')
        Patient.objects.filter(user__in=[self.doctor_user, self.biller_user]).delete()
        self.patient_user = User.objects.create_user(username='help_patient', password='pw')

        self.doc_topic = HelpTopic.objects.create(
            key='prescription',
            title='Writing a Prescription',
            area='prescription',
            page_url_names=['doctor:dashboard', 'prescription'],
            roles='doctor',
            summary='How to write and save prescriptions.',
            body='1. Open visit\n2. Add medicines\n\n:::tip\nUse saved mixes.\n:::\n\n:::warning\nCheck dosage.\n:::',
            order=1,
            is_active=True,
        )
        self.biller_topic = HelpTopic.objects.create(
            key='billing',
            title='Collecting Payment',
            area='billing',
            page_url_names=['billing:bill_list'],
            roles='biller',
            summary='Record payment on a bill.',
            body='1. Open bill\n2. Mark paid',
            order=2,
            is_active=True,
        )
        self.frontdesk_topic = HelpTopic.objects.create(
            key='appointments',
            title='Scheduling Visits',
            area='daily_work',
            page_url_names=['appointment:manage_appointments'],
            roles='frontdesk',
            summary='Manage daily appointments.',
            body='Tip: Confirm slots early.',
            order=3,
            is_active=True,
        )
        self.all_topic = HelpTopic.objects.create(
            key='getting_started',
            title='Getting Started',
            area='daily_work',
            page_url_names=['doctor:dashboard'],
            roles='all',
            summary='Overview of the clinic panel.',
            body='## Welcome\n1. Check sidebar',
            order=0,
            is_active=True,
        )

    def test_markdown_renderer(self):
        html = self.doc_topic.render_body()
        self.assertIn('help-steps', html)
        self.assertIn('help-callout-tip', html)
        self.assertIn('help-callout-warning', html)
        self.assertIn('Use saved mixes.', html)

    def test_role_filtering_in_help_center(self):
        self.client.force_login(self.doctor_user)
        resp = self.client.get(reverse('doctor:help_center'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Writing a Prescription')
        self.assertContains(resp, 'Getting Started')
        self.assertNotContains(resp, 'Collecting Payment')

        self.client.force_login(self.biller_user)
        resp_b = self.client.get(reverse('doctor:help_center'))
        self.assertEqual(resp_b.status_code, 200)
        self.assertContains(resp_b, 'Collecting Payment')
        self.assertContains(resp_b, 'Scheduling Visits')
        self.assertContains(resp_b, 'Getting Started')
        self.assertNotContains(resp_b, 'Writing a Prescription')

    def test_drawer_endpoint_and_empty_state(self):
        self.client.force_login(self.doctor_user)
        resp = self.client.get(reverse('doctor:help_drawer'), {'view_name': 'doctor:dashboard', 'url_name': 'dashboard'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'How to write and save prescriptions.')
        self.assertContains(resp, 'Overview of the clinic panel.')

        empty_resp = self.client.get(reverse('doctor:help_drawer'), {'view_name': 'doctor:unknown', 'url_name': 'unknown'})
        self.assertEqual(empty_resp.status_code, 200)
        self.assertContains(empty_resp, 'Is page ki help abhi nahi hai')
        self.assertContains(empty_resp, 'Help Center kholein')
        self.assertContains(empty_resp, reverse('doctor:help_center'))

    def test_article_role_restriction_and_patient_blocked(self):
        self.client.force_login(self.biller_user)
        resp = self.client.get(reverse('doctor:help_article', args=['prescription']))
        self.assertEqual(resp.status_code, 404)

        resp_ok = self.client.get(reverse('doctor:help_article', args=['billing']))
        self.assertEqual(resp_ok.status_code, 200)
        self.assertContains(resp_ok, 'Collecting Payment')

        self.client.force_login(self.patient_user)
        resp_patient = self.client.get(reverse('doctor:help_drawer'))
        self.assertEqual(resp_patient.status_code, 302)
        resp_patient_ajax = self.client.get(reverse('doctor:help_drawer'), HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp_patient_ajax.status_code, 403)

    def test_every_doctor_panel_url_has_active_help_topic(self):
        from django.core.management import call_command
        from doctor.models import HelpTopic

        call_command('load_help_topics', verbosity=0)

        doctor_panel_urls = [
            'doctor:dashboard',
            'doctor:my_profile',
            'doctor:manage_patients',
            'doctor:add_patient',
            'doctor:import_patients',
            'doctor:view_patient',
            'doctor:edit_patient',
            'doctor:edit_family',
            'doctor:billing',
            'doctor:staff',
            'doctor:add_staff',
            'doctor:edit_staff',
            'doctor:manage_leaves',
            'doctor:settings',
            'doctor:old_data_upload',
            'doctor:feedback_list',
            'doctor:therapy:therapy_list',
            'doctor:therapy:therapy_edit',
            'doctor:therapy:therapy_sessions',
            'doctor:therapy:therapy_session_detail',
            'doctor:help_center',
            'doctor:help_article',
            'appointment:manage_appointments',
            'appointment:add_appointment',
            'appointment:appointment_detail',
            'appointment:start_visit',
            'appointment:prescription',
            'medicine:manage_medicine',
            'medicine:add_medicine',
            'medicine:edit_medicine',
            'medicine:restock',
            'medicine:low_stock',
            'medicine:medicine_types',
            'medicine:vendor_list',
            'medicine:add_vendor',
            'medicine:edit_vendor',
            'medicine:purchase_list',
            'medicine:add_purchase',
            'medicine:edit_purchase',
            'medicine:purchase_detail',
            'medicine:purchase_medicines',
            'medicine:import_medicine',
            'billing:payment_settings',
            'billing:bill_list',
            'billing:add_bill',
            'billing:bill_detail',
            'billing:print_bill',
            'clinic:settings',
            'panel_settings',
            'expenses:expense_list',
            'expenses:add_expense',
            'expenses:edit_expense',
            'expenses:expense_detail',
            'expenses:pending_expenses',
            'expenses:category_list',
            'expenses:add_category',
            'expenses:edit_category',
            'case_files:list',
            'case_files:builder',
            'case_files:print_page',
            'case_files:print_all',
            'reports_archive:export_data',
            'reports_archive:archive_records',
            'reports_archive:archived_appointments',
            'reports_archive:archived_bills',
            'reports_archive:archived_expenses',
            'notifications:inbox',
        ]

        active_topics = list(HelpTopic.objects.filter(is_active=True))
        missing = [
            url_name
            for url_name in doctor_panel_urls
            if not any(t.matches_url(url_name, url_name.split(':')[-1]) for t in active_topics)
        ]
        self.assertEqual(missing, [], f'Doctor-panel URLs missing an active HelpTopic: {missing}')

    def test_all_active_help_topics_have_complete_translations(self):
        import re
        from django.core.management import call_command
        from doctor.models import HelpTopic, HelpTopicTranslation

        call_command('load_help_topics', verbosity=0)
        filler_phrases = (
            'इस पेज पर ऐसे करें',
            'स्क्रीन पर ये बटन',
            'આ પેજ પર આ રીતે',
            'સ્ક્રીન પર આ બટન',
            'on this page:',
            'look for these button and menu labels',
        )
        for topic in HelpTopic.objects.filter(is_active=True):
            source_steps = len(re.findall(r'^\s*\d+\.\s', topic.body, re.MULTILINE))
            for language in ('hi', 'gu', 'en'):
                with self.subTest(topic=topic.key, language=language):
                    translation = HelpTopicTranslation.objects.get(topic=topic, lang=language)
                    translated_steps = len(re.findall(r'^\s*\d+\.\s', translation.body, re.MULTILINE))
                    self.assertEqual(translated_steps, source_steps)
                    content = f'{translation.title}\n{translation.summary}\n{translation.body}'.casefold()
                    self.assertFalse(any(phrase.casefold() in content for phrase in filler_phrases))


