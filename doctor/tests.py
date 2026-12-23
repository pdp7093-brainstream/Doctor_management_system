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
        self.assertFalse(self.CaseFilePage.objects.filter(patient=self.patient1, page_number=2).exists())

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
        self.assertEqual(list(self.CaseFilePage.objects.filter(patient=self.patient1).values_list('page_number', flat=True)), [1, 2])
        self.assertEqual(list(self.CaseFilePage.objects.filter(patient=self.patient2).values_list('page_number', flat=True)), [1])

        r_del = self.client.post(save_p1, data=json.dumps({'page_number': 2, 'visit_ids': []}), content_type='application/json')
        self.assertEqual(r_del.status_code, 200)
        self.assertTrue(r_del.json()['deleted'])
        self.assertEqual(list(self.CaseFilePage.objects.filter(patient=self.patient1).values_list('page_number', flat=True)), [1])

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
        self.assertEqual(self.client.post(single).json()['numbers'], [2])
        self.assertIsNone(self.patient1.case_file_pages.first().last_printed_at)
        self.assertIsNotNone(self.patient1.case_file_pages.last().last_printed_at)
        self.assertEqual(self.client.post(whole).json()['numbers'], [1, 2])
        self.assertFalse(self.patient1.case_file_pages.filter(last_printed_at__isnull=True).exists())

    def test_print_badge_changes_only_when_page_entries_change(self):
        import json
        from doctor.hashid import encode_id

        hid = encode_id(self.patient1.pk)
        self.client.force_login(self.doctor_user)
        page = self.patient1.case_file_pages.create(page_number=1)
        page.entries.create(visit=self.v1_old)
        printed = self.client.post(reverse('case_files:print_page', args=[hid, 1])).json()
        url = reverse('case_files:save', args=[hid])
        for ids, expected in [([self.v1_old.pk], printed['badge']),
                              ([self.v1_old.pk, self.v1_new.pk], 'Changed since last print')]:
            response = self.client.post(url, json.dumps({'page_number': 1, 'visit_ids': ids}),
                                        content_type='application/json')
            self.assertEqual(response.json()['pages'][0]['badge'], expected)
            self.assertContains(self.client.get(reverse('case_files:builder', args=[hid])), expected)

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
        result = self.save_case_page(1, [self.v1_old])
        self.assertEqual(result.status_code, 200)
        self.assertEqual(page.entries.get().pk, retained.pk)
        self.assertEqual(result.json()['pages'][0]['badge'], 'Changed since last print')
        self.assertEqual(self.save_case_page(2, [self.v1_new]).status_code, 200)

    def test_move_to_new_page_then_existing_page_keeps_numbers(self):
        from django.utils import timezone

        source = self.patient1.case_file_pages.create(page_number=1)
        source.entries.create(visit=self.v1_old)
        entry = source.entries.create(visit=self.v1_new)
        source.last_printed_at = timezone.now()
        source.save(update_fields=['last_printed_at'])
        result = self.save_case_page('new', [self.v1_new], move_from=1, move_visit_id=self.v1_new.pk, used_fraction=0.5)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['pages'][0]['badge'], 'Changed since last print')
        entry.refresh_from_db()
        self.assertEqual(entry.page.page_number, 2)
        result = self.save_case_page(2, [self.v1_new, self.v1_old], move_from=1, move_visit_id=self.v1_old.pk, used_fraction=1)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.patient1.case_file_pages.get().page_number, 2)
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
