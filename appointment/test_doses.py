from datetime import time, timedelta
from decimal import Decimal
from importlib import import_module

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from billing.models import BillItem
from doctor.case_file_views import _serialize_visit_for_case_file
from doctor.hashid import encode_id
from doctor.models import InnerMember
from medicine import doses
from medicine.models import Medicine, MedicineType, MedicineVariant
from .models import Appointment, Prescription, PrescriptionItem, Visit, parse_dosage


class DoseMathTests(SimpleTestCase):
    def test_conversions(self):
        for unit, target, value in [('tsp', 'ml', '5'), ('ratti', 'g', '0.1215'),
                                    ('masha', 'g', '0.972'), ('mg', 'g', '0.001')]:
            self.assertEqual(doses.convert(1, unit, target), Decimal(value))
        self.assertIsNone(doses.convert(1, 'tsp', 'g'))
        self.assertIsNone(doses.convert(1, 'drop', 'ml'))

    def test_packs_round_only_once(self):
        self.assertEqual(doses.pack_quantity([1, 0, 1, 0], 7, 'tab', 1, 'tab'), 14)
        self.assertEqual(doses.pack_quantity([1, 0, 1, 0], 31, 'tab', 60, 'tab'), 2)
        self.assertEqual(doses.pack_quantity([2, 0, 2, 0], 15, 'tsp', 200, 'ml'), 2)
        self.assertEqual(doses.pack_quantity([2, 0, 2, 0], 10, 'tsp', 200, 'ml'), 1)
        self.assertEqual(doses.pack_quantity([2, 0, 2, 0], 7, 'ratti', 1, 'g'), 4)
        self.assertEqual(doses.pack_quantity([Decimal('.5')], 3, 'cap', 1, 'cap'), 2)

    def test_manual(self):
        self.assertIsNone(doses.pack_quantity([1], 7, 'apply', 1, 'g'))
        self.assertIsNone(doses.pack_quantity([1], 7, 'tab', None, 'tab'))
        self.assertIsNone(doses.pack_quantity([1], 7, 'tsp', 100, 'g'))
        self.assertIsNone(doses.pack_quantity([1], 7, 'ml', 10, 'ml', manual=True))

    def test_fraction_parsing_and_print(self):
        parts = parse_dosage('0.5-¼-0.75-1½ (after_food)')[:4]
        self.assertEqual(parts[0], Decimal('0.5'))
        self.assertEqual(doses.dose_label(parts, 'tab'), '½ – ¼ – ¾ – 1½ tab')
        self.assertEqual(doses.dose_label([1, 0, 1, 0], 'tab'), '1 – 0 – 1 – 0 tab')
        self.assertEqual(doses.dose_label([2, 0, 2, 0], 'tsp'), '2 – 0 – 2 – 0 tsp')
        self.assertEqual(doses.dose_label([0, 2, 0, 0], 'tsp'), '0 – 2 – 0 – 0 tsp')
        self.assertEqual(doses.dose_label([2, 0, 2, 0], 'ratti'), '2 – 0 – 2 – 0 ratti')
        self.assertEqual(doses.dose_label([0] * 4, 'apply'), 'Apply externally')
        self.assertEqual(doses.quantity_label(14, 1, 'tab'), '14 tab')
        self.assertEqual(doses.quantity_label(2, Decimal('200.00'), 'ml'), '2 × 200 ml')


@override_settings(DEBUG=True)
class DoseWorkflowTests(TestCase):
    def setUp(self):
        user = User.objects.create_user('dose-doc')
        self.client.force_login(user)
        doctor = InnerMember.objects.create(user=user, role='doctor', is_owner=True)
        patient = User.objects.create_user('dose-patient').patient
        appointment = Appointment.objects.create(patient=patient, doctor=doctor,
            appointment_date=timezone.localdate(), time_slot=time(9))
        self.visit = Visit.objects.create(patient=patient, doctor=doctor, appointment=appointment)
        self.rx = Prescription.objects.create(visit=self.visit)
        self.kind = MedicineType.objects.create(name='Demo syrup', default_unit='tsp',
            allowed_units=['tsp', 'ml'], quick_steps='0.5,1,2,3')
        data = dict(name="Demo", medicine_type=self.kind.pk, power="sample", stock=50,
                    cost_price=1, selling_price=10, pack_size=200, pack_unit="ml", low_stock_alert=10)
        self.client.post(reverse("medicine:add_medicine"), data)
        self.variant = Medicine.objects.get(name="Demo").variants.get()
        self.url = reverse('appointment:prescription', args=[encode_id(self.visit.pk)])

    def prescribe(self, **extra):
        data = {'case_no': 'DOSE-100', 'variant_id[]': self.variant.pk, 'item_id[]': '', 'morning': '2', 'afternoon': '0',
                'evening': '2', 'night': '0', 'days': '15', 'meal': 'after_food', 'anupana': '',
                'medicine_notes': '', 'should_deduct[]': '0', 'complete_visit': '1',
                'dose_unit': 'tsp', 'quantity': ''}
        self.client.post(self.url, {**data, **extra})
        self.variant.refresh_from_db()

    def mix_data(self):
        import json
        other = Medicine.objects.create(name='Second powder', medicine_type=self.kind)
        variant = other.variants.create(power="sample", stock=50, cost_price=1,
                                        selling_price=10, pack_size=200, pack_unit="ml")
        self.other = variant
        return {'variant_id[]': 'mix', 'mix[]': json.dumps(dict(
            name='Custom blend', hidden=True, parts=[
                dict(id=self.variant.pk, quantity='50'), dict(id=variant.pk, quantity='100'),
            ]))}

    def test_mix_price_and_list(self):
        import json
        parts = []
        for name, price, size, qty in [
            ('Ashwagandha Churna', 180, 100, 50),
            ('Shatavari Test', 200, 100, 50),
            ('Mulethi', 90, 50, 25),
        ]:
            medicine = Medicine.objects.create(name=name, short_name=name[:4], medicine_type=self.kind)
            variant = medicine.variants.create(power='sample', stock=5, cost_price=1,
                                               selling_price=price, pack_size=size, pack_unit='g')
            parts.append(dict(id=variant.pk, quantity=qty))
        self.prescribe(**{'variant_id[]': 'mix', 'mix[]': json.dumps(dict(
            name='Daily blend', hidden=False, parts=parts))})
        self.assertEqual(BillItem.objects.get().total_price, Decimal('235.00'))
        listing = self.client.get(self.url)
        self.assertContains(listing, '125 g · ₹235')
        self.assertContains(listing, '1 item · 1 mix')
        self.assertContains(listing, 'class="mix-chip"', count=3)
        self.assertNotContains(listing, 'Will deduct')

    def test_mix_rounds_only_final_price(self):
        data = self.mix_data()
        for variant in (self.variant, self.other):
            variant.selling_price = Decimal('1.00')
            variant.pack_size = 25000
            variant.save()
        self.prescribe(**data)
        self.assertEqual(BillItem.objects.get().total_price, Decimal('0.01'))

    def test_autosaved_mix_reload_edit_complete_resave_and_delete(self):
        import json
        data = self.mix_data()
        for variant in (self.variant, self.other):
            variant.stock, variant.pack_size, variant.pack_unit, variant.unit = 10, 100, 'g', 'jar'
            variant.save()
        post = dict(morning=1, afternoon=0, evening=0, night=1, days=7, meal='after_food',
                    anupana='', medicine_notes='', dose_unit='tsp', quantity='',
                    **{'item_id[]': '', 'should_deduct[]': '0', **data})
        response = self.client.post(self.url, {**post, 'row_action': 'save'})
        post['item_id[]'] = response.json()['id']
        self.assertContains(self.client.get(self.url), 'Custom blend')
        post['mix[]'] = json.dumps(dict(json.loads(post['mix[]']), name='Edited blend'))
        self.client.post(self.url, {**post, 'row_action': 'save'})
        self.assertContains(self.client.get(self.url), 'Edited blend')
        self.assertEqual(self.rx.items.count(), 1)
        self.variant.refresh_from_db()
        self.assertEqual(self.variant.stock_qty_base, 1000)
        self.assertFalse(BillItem.objects.exists())
        for action in ('complete_visit', 'update_prescription'):
            self.client.post(self.url, {**post, action: '1', 'case_no': 'DOSE-100'})
            self.variant.refresh_from_db()
            self.other.refresh_from_db()
            self.assertEqual(self.variant.stock_qty_base, 950)
            self.assertEqual(self.variant.stock_label, '9.5 jars (950 g)')
            self.assertEqual(self.other.stock_qty_base, 900)
        for _ in range(2):
            self.client.post(self.url, {'row_action': 'delete', 'item_id[]': post['item_id[]']})
        self.assertNotContains(self.client.get(self.url), 'Edited blend')
        for variant in (self.variant, self.other):
            variant.refresh_from_db()
            self.assertEqual(variant.stock_qty_base, 1000)
            self.assertEqual(variant.stock, 10)

    def test_normal_ml_exact_stock(self):
        self.prescribe(morning=5, evening=0, days=10, dose_unit='ml')
        self.assertEqual(self.variant.stock_qty_base, 9950)
        self.assertEqual(self.variant.stock, Decimal('49.75'))

    def test_store_all_counts_variants(self):
        self.variant.medicine.variants.create(power='extra', stock=2, selling_price=10, cost_price=1)
        response = self.client.get(reverse('medicine:manage_medicine'))
        self.assertEqual(response.context['medicine_tab_counts']['all'],
                         response.context['medicines'].paginator.count)

    def test_mix_stock_bill_print(self):
        self.prescribe(**self.mix_data())
        self.other.refresh_from_db()
        self.assertEqual((self.variant.stock, self.other.stock), (Decimal('49.75'), Decimal('49.5')))
        self.assertEqual((self.variant.stock_qty_base, self.other.stock_qty_base), (9950, 9900))
        bill = BillItem.objects.get()
        self.assertEqual((bill.medicine_name, bill.power, bill.total_price), ('Custom blend', '150 ml', Decimal('7.50')))
        url = reverse('appointment:print_prescription', args=[encode_id(self.visit.pk)])
        response = self.client.get(url)
        self.assertContains(response, 'Custom blend')
        self.assertNotContains(response, 'Second powder')
        mix = self.rx.items.get().mix
        mix.hide_on_print = False
        mix.save()
        self.assertContains(self.client.get(url), 'Second powder 100 ml')

    def later_visit(self, hour=11, member=None):
        appt = Appointment.objects.create(patient=self.visit.patient, doctor=self.visit.doctor,
            appointment_date=timezone.localdate(), time_slot=time(hour), family_member=member)
        visit = Visit.objects.create(patient=self.visit.patient, doctor=self.visit.doctor, appointment=appt)
        return visit, reverse('appointment:prescription', args=[encode_id(visit.pk)])

    def new_item(self, prescription, variant=None):
        return PrescriptionItem.objects.create(prescription=prescription, medicine_variant=variant or self.variant,
            dosage='2-0-2-0 (after_food)', dose_unit='tsp', days=15, sevan_kaal='after_food')

    def test_serial_sequence_and_family(self):
        from accounts.models import FamilyMember
        items = [self.new_item(self.rx) for _ in range(4)]
        self.assertEqual([item.sr_no for item in items], [1,2,3,4])
        later, url = self.later_visit()
        rx = Prescription.objects.create(visit=later)
        item = self.new_item(rx)
        self.assertEqual(item.sr_no, 5)
        item.delete()
        self.assertEqual(self.new_item(rx).sr_no, 6)
        member = FamilyMember.objects.create(patient=self.visit.patient, name='Mira', relation='Sister')
        family, family_url = self.later_visit(13, member)
        self.assertNotContains(self.client.get(family_url), 'Continue from previous')
        self.assertEqual(self.new_item(Prescription.objects.create(visit=family)).sr_no, 1)
        result = self.client.post(family_url, {'row_action':'continue', 'source_id':items[0].pk})
        self.assertFalse(result.json()['html'].strip())
        self.assertEqual(family.prescription.items.count(), 1)

    def test_continue_billing_stock_and_dose_change(self):
        self.visit.patient.case_no = "DOSE-100"
        self.visit.patient.save(update_fields=["case_no"])
        source = self.new_item(self.rx)
        Visit.objects.filter(pk=self.visit.pk).update(visted_status='completed')
        later, self.url = self.later_visit()
        for _ in range(2):
            self.client.post(self.url, {'row_action':'continue', 'source_id':source.pk})
        item = later.prescription.items.get()
        self.assertEqual((item.sr_no, item.continued_from), (1, source))
        self.assertContains(self.client.get(self.url), 'Continued · No. 1')
        print_url = reverse('appointment:print_prescription', args=[encode_id(later.pk)])
        printed = self.client.get(print_url)
        self.assertContains(printed, f'Continue No. 1 — from Visit 1 · {timezone.localdate():%d %b %Y}')
        self.assertContains(printed, 'class="continuation-row"', count=1)
        self.assertContains(printed, 'colspan="6"')
        self.assertNotContains(printed, 'class="rx-item"')
        box = _serialize_visit_for_case_file(later, 2)
        html = render_to_string('doctor/partials/case_file_box.html', {'box': box})
        self.assertIn('colspan="5"', html)
        self.assertIn('Continue No. 1 — from Visit 1', html)
        self.assertNotContains(printed, 'Demo')
        self.prescribe(**{'row_action':'save', 'item_id[]':item.pk, 'morning':'1'})
        printed = self.client.get(print_url)
        self.assertContains(printed, 'Demo (dose changed)')
        self.assertNotContains(printed, 'Continue No.')
        self.prescribe(**{'item_id[]':item.pk, 'morning':'1'})
        self.assertEqual(self.variant.stock_qty_base, 9775)
        self.assertEqual(BillItem.objects.get().medicine_name, 'Demo')
        box = _serialize_visit_for_case_file(later, 1)
        self.assertTrue(box['medicines'][0]['dose_changed'])
        self.assertEqual(box['medicines'][0]['num'], 1)

    def test_history_unavailable_and_out_of_stock(self):
        self.new_item(self.rx)
        visit, url = self.later_visit()
        self.variant.stock = 0
        self.variant.save()
        self.assertContains(self.client.get(url, {'history':'medicines'}), 'Out of stock')
        self.variant.delete()
        history = self.client.get(url, {'history':'medicines'})
        self.assertContains(history, 'Medicine deleted')
        self.assertContains(history, 'Demo')

    def test_history_json_returns_items_grouped_by_visit_including_mixes(self):
        self.prescribe(**self.mix_data())
        self.visit.diagnosis = 'Current visit diagnosis'
        self.visit.save(update_fields=['diagnosis'])
        older_appt = Appointment.objects.create(
            patient=self.visit.patient, doctor=self.visit.doctor,
            appointment_date=timezone.localdate() - timedelta(days=1), time_slot=time(9),
        )
        older_visit = Visit.objects.create(patient=self.visit.patient, doctor=self.visit.doctor,
                                           appointment=older_appt, diagnosis='Older diagnosis')
        older_rx = Prescription.objects.create(visit=older_visit)
        self.new_item(older_rx)
        later, url = self.later_visit(12)

        response = self.client.get(url, {'history': 'medicines'}, HTTP_ACCEPT='application/json')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        payload = response.json()
        self.assertEqual([group['id'] for group in payload['visits']], [self.visit.pk, older_visit.pk])
        self.assertEqual(payload['visits'][0]['diagnosis'], 'Current visit diagnosis')
        mix = next(item for item in payload['visits'][0]['items'] if item['mix_parts'])
        self.assertEqual(mix['name'], 'Custom blend')
        self.assertEqual([part['name'] for part in mix['mix_parts']], ['Demo', 'Second powder'])
        self.assertEqual(payload['visits'][1]['items'][0]['name'], 'Demo')

    def test_mix_case_file_and_continue(self):
        self.prescribe(**self.mix_data())
        source = self.rx.items.get()
        later, url = self.later_visit()
        self.assertContains(self.client.get(url), 'Continue from previous')
        self.assertContains(self.client.get(url, {'history':'medicines'}), 'Second powder · 100 ml')
        result = self.client.post(url, {'row_action':'continue', 'source_id':source.pk})
        self.assertIn('data-edit-dose', result.json()['html'])
        item = later.prescription.items.get()
        self.assertEqual(item.mix.ingredients.count(), 2)
        self.assertTrue(item.mix.hide_on_print)
        self.assertEqual(item.sr_no, source.sr_no)
        self.assertEqual(self.new_item(later.prescription).sr_no, 2)
        box = _serialize_visit_for_case_file(later, 1)
        html = render_to_string('doctor/partials/case_file_box.html', {'box': box})
        self.assertIn('Continue No. 1 — from Visit 1', html)
        self.assertIn('colspan="6"', html)
        self.assertLess(html.index('continuation-row'), html.index('<td>2</td>'))
        self.assertNotIn('Second powder', html)
        self.assertNotIn('Custom blend', html)

    def test_grouped_continuations_and_new_item_order(self):
        from datetime import timedelta
        from .continuations import medicine_section
        first = self.new_item(self.rx)
        extra = self.variant.medicine.variants.create(power='Other', stock=10, selling_price=5,
                                                     cost_price=1, pack_unit='ml', pack_size=100)
        middle, _ = self.later_visit(10)
        second = self.new_item(Prescription.objects.create(visit=middle), extra)
        yesterday = timezone.localdate() - timedelta(days=1)
        Appointment.objects.filter(pk=self.visit.appointment_id).update(appointment_date=yesterday)
        later, url = self.later_visit(11)
        last = self.new_item(Prescription.objects.create(visit=later),
                             self.variant.medicine.variants.create(power='New', stock=3, cost_price=2,
                                                                   pack_unit='ml', pack_size=200))
        self.client.post(url, {'row_action':'continue', 'source_id':[second.pk, first.pk]})
        items = list(later.prescription.items.all())
        self.assertEqual([row.sr_no for row in items], [1, 2, 3])
        Visit.objects.filter(pk__in=[self.visit.pk, middle.pk]).update(visted_status='completed')
        line, full = medicine_section(items)
        self.assertEqual(line, 'Continue No. 1 (Visit 1), No. 2 (Visit 2)')
        self.assertEqual(full, [last])

    def test_mix_shortage_rolls_back(self):
        data = self.mix_data()
        self.other.stock = 0
        self.other.save(update_fields=['stock'])
        self.prescribe(**data)
        self.assertEqual(self.variant.stock, 50)
        self.assertEqual(self.variant.stock_qty_base, 10000)
        self.assertFalse(self.rx.items.exists())
        self.assertFalse(BillItem.objects.exists())

    def test_mix_edit_remove(self):
        import json
        data = self.mix_data()
        post = dict(case_no='DOSE-100', morning=1, afternoon=0, evening=0, night=1,
                    days=7, meal='after_food', anupana='', medicine_notes='', dose_unit='tsp',
                    quantity='', **{'item_id[]': '', **data})
        self.client.post(self.url, post)
        item = self.rx.items.get()
        self.assertContains(self.client.get(self.url), 'Second powder 100 ml')
        post['item_id[]'] = item.pk
        post['mix[]'] = json.dumps(dict(json.loads(post['mix[]']), name='Edited', price='25'))
        self.client.post(self.url, post)
        mix = self.rx.items.get().mix
        self.assertEqual((mix.name, mix.price), ('Edited', 25))
        self.client.post(self.url, {'case_no': 'DOSE-100'})
        self.assertFalse(self.rx.items.exists())

    def assert_dispensed(self, qty, packs=None):
        self.assertEqual(self.rx.items.get().quantity, qty)
        self.assertEqual(BillItem.objects.get().quantity, qty)
        self.assertEqual(self.variant.stock, 50 - (qty if packs is None else packs))

    def test_family_case_and_prints(self):
        from accounts.models import FamilyMember
        member = FamilyMember.objects.create(patient=self.visit.patient, name='Renu Shah', relation='Sister')
        appointment = self.visit.appointment
        appointment.family_member = member
        appointment.save()
        self.prescribe()
        hid = 'f-' + encode_id(member.pk)
        member.refresh_from_db()
        self.assertEqual(member.case_no, 'DOSE-100')
        listing = self.client.get(reverse('case_files:list'), {'search': member.case_no})
        self.assertContains(listing, member.name)
        self.assertContains(listing, 'Family of')
        self.assertEqual(listing.context['patients'][0].completed_visits_count, 1)
        payload = {'visit_ids': [self.visit.pk]}
        for key, status in [(encode_id(member.patient_id), 400), (hid, 200)]:
            result = self.client.post(reverse('case_files:save', args=[key]), payload, content_type='application/json')
            self.assertEqual(result.status_code, status)
        bill = self.visit.bills.get()
        bill.payment_status = 'paid'
        bill.payment_method = 'cash'
        bill.save()
        for route, key in [('appointment:print_prescription', encode_id(self.visit.pk)),
                           ('billing:print_bill', encode_id(self.visit.pk)), ('case_files:builder', hid),
                           ('case_files:print_all', hid)]:
            response = self.client.get(reverse(route, args=[key]))
            self.assertContains(response, member.name)
            self.assertContains(response, member.case_no)

    def test_edit_without_strength_preserves_dispensing_record(self):
        pk = self.variant.pk
        url = reverse("medicine:edit_medicine", args=[encode_id(self.variant.medicine_id)])
        response = self.client.post(url, dict(name="Demo", medicine_type=self.kind.pk, stock=50,
                                    cost_price=1, selling_price=12, pack_size=100, pack_unit="ml",
                                    low_stock_alert=10))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.variant.medicine.variants.get().pk, pk)
        self.prescribe()
        self.assert_dispensed(3)
        line = BillItem.objects.get()
        self.assertEqual((line.medicine_variant_id, line.power, line.total_price), (pk, "", 36))

    def test_bill_stock_and_both_prints(self):
        self.prescribe()
        self.assert_dispensed(2, Decimal("1.5"))
        self.variant.pack_size = 50
        self.variant.save()
        response = self.client.get(reverse('appointment:print_prescription', args=[encode_id(self.visit.pk)]))
        box = _serialize_visit_for_case_file(self.visit, 1)
        for html in [response.content.decode(), render_to_string('doctor/partials/case_file_box.html', {'box': box})]:
            self.assertIn('2 – 0 – 2 – 0 tsp<', html)
            self.assertIn('2 × 200 ml', html)

    def test_fraction_markup_in_list_print_and_case_file(self):
        self.prescribe(morning='1.5', afternoon='0.25', evening='0.75', night='0.5')
        print_url = reverse('appointment:print_prescription', args=[encode_id(self.visit.pk)])
        box = _serialize_visit_for_case_file(self.visit, 1)
        listing = self.client.get(self.url).content.decode()
        printed = self.client.get(print_url).content.decode()
        case_file = render_to_string('doctor/partials/case_file_box.html', {'box': box})
        for html in (listing, printed, case_file):
            self.assertIn('1<span class="frac">½</span>', html)
            self.assertIn('<span class="frac">¼</span>', html)
            self.assertIn('<span class="frac">¾</span>', html)
        self.assertIn('<span class="frac">½</span> tsp</strong>', listing)

    def test_shared_dose_label_and_screen_only_volumes(self):
        self.prescribe(morning='1.5', afternoon='1.5', evening='1', night='0.5')
        visit_id = encode_id(self.visit.pk)
        appointment_id = encode_id(self.visit.appointment_id)
        patient_id = encode_id(self.visit.patient_id)
        page = self.visit.patient.case_file_pages.create(page_number=1)
        page.entries.create(visit=self.visit)
        half = '<span class="frac">½</span>'
        label = f'1{half} – 1{half} – 1 – {half} tsp'
        tooltip = '7.5 · 7.5 · 5 · 2.5 ml · 22.5 ml/day'
        for name, args, screen in [
            ('appointment:prescription', [visit_id], True),
            ('appointment:appointment_detail_modal', [appointment_id], True),
            ('case_files:builder', [patient_id], True),
            ('appointment:print_prescription', [visit_id], False),
            ('case_files:print_page', [patient_id, 1], False),
            ('case_files:print_all', [patient_id], False),
        ]:
            with self.subTest(name=name):
                response = self.client.get(reverse(name, args=args))
                self.assertContains(response, label + '<')
                if screen:
                    self.assertContains(response, tooltip + '"')
                else:
                    self.assertNotContains(response, 'ml/day')
        self.client.force_login(self.visit.patient.user)
        portal = self.client.get(reverse('appointment:appointment_detail', args=[appointment_id]))
        self.assertContains(portal, label + '<')
        self.assertContains(portal, tooltip + '"')

    def test_override_and_decimal(self):
        self.prescribe(morning='½', evening='0', quantity='3')
        self.assert_dispensed(3)
        self.assertEqual(self.rx.items.get().dose_parts[0], Decimal('0.5'))

    def test_reject_disallowed_unit_and_missing_quantity(self):
        self.prescribe(dose_unit='tab', quantity='3')
        self.assertFalse(self.rx.items.exists())
        self.variant.pack_size, self.variant.pack_unit = None, ''
        self.variant.save()
        self.prescribe()
        self.assertFalse(self.rx.items.exists())
        self.assertEqual(self.variant.stock, 50)
        self.prescribe(quantity='1')
        self.assert_dispensed(1)

    def test_external_use_manual(self):
        self.kind.default_unit = 'apply'
        self.kind.allowed_units = ['apply']
        self.kind.save()
        self.prescribe(dose_unit='apply', morning='0', evening='0')
        self.assertFalse(self.rx.items.exists())
        self.prescribe(dose_unit='apply', morning='0', evening='0', quantity='1')
        self.assert_dispensed(1)
        self.assertEqual(self.rx.items.get().dose_display, 'Apply externally')

    def test_configuration_and_missing_filter(self):
        url = reverse('medicine:manage_medicine')
        self.assertNotContains(self.client.get(url, {'pack': 'missing'}), 'Demo sample')
        self.variant.pack_size, self.variant.pack_unit = None, ''
        self.variant.save()
        self.assertContains(self.client.get(url, {'pack': 'missing'}), 'Demo sample')
        self.client.post(reverse('medicine:edit_medicine_type', args=[self.kind.pk]), {
            'name': self.kind.name, 'default_unit': 'ml', 'allowed_units': ['tsp'],
            'quick_steps': '½,1,2', 'manual_quantity': 'on', 'is_active': 'on',
        })
        self.kind.refresh_from_db()
        self.assertEqual(self.kind.allowed_units, ['ml', 'tsp'])
        self.assertEqual(self.kind.quick_steps, '0.5,1,2')
        self.assertTrue(self.kind.manual_quantity)
        self.assertContains(self.client.get(self.url), 'modal_dose_unit')
        self.assertContains(self.client.get(reverse('medicine:edit_medicine',
                            args=[encode_id(self.variant.medicine_id)])), 'pack_size')

    def test_migration_does_not_rewrite_original_text(self):
        from django.apps import apps
        from django.db import connection
        item = PrescriptionItem.objects.create(prescription=self.rx, medicine_variant=self.variant,
            dosage='1.50-0-0-0 (after_food)', days=1)
        PrescriptionItem.objects.filter(pk=item.pk).update(dose_unit='')
        migration = import_module('appointment.migrations.0031_dose_units')
        migration.assign_units(apps, type('Editor', (), {'connection': connection}))
        item.refresh_from_db()
        self.assertEqual(item.dose_unit, 'tsp')
        self.assertEqual(item.dosage, '1.50-0-0-0 (after_food)')

    def test_insufficient_stock_rolls_back_bill_and_deduction(self):
        self.prescribe(quantity='51')
        self.assertFalse(BillItem.objects.exists())
        self.assertEqual(self.variant.stock, 50)
        self.assertFalse(self.rx.items.exists())

    def test_pack_fields_save_and_clear(self):
        data = dict(name="Second", medicine_type=self.kind.pk, cost_price=2, selling_price=3,
                    stock=17, low_stock_alert=2, pack_size="25.5", pack_unit="ml")
        self.client.post(reverse('medicine:add_medicine'), data)
        variant = MedicineVariant.objects.get(medicine__name='Second')
        self.assertEqual(variant.pack_size, Decimal('25.5'))
        self.assertEqual(variant.pack_unit, 'ml')
        edit = reverse('medicine:edit_medicine', args=[encode_id(variant.medicine_id)])
        data.update({'pack_size': '0'})
        self.client.post(edit, data)
        variant.refresh_from_db()
        self.assertEqual(variant.pack_size, Decimal('25.5'))
        data.update({'pack_size': '', 'pack_unit': ''})
        self.client.post(edit, data)
        variant.refresh_from_db()
        self.assertIsNone(variant.pack_size)
        self.assertEqual(variant.stock, 17)

    def test_type_creation_and_grouped_search(self):
        url = reverse('medicine:medicine_types')
        self.assertContains(self.client.get(url), 'name="default_unit"')
        self.client.post(url, {'name': 'Special', 'default_unit': 'ratti',
                               'allowed_units': ['mg', 'masha'], 'quick_steps': '1,2,4'})
        self.assertEqual(MedicineType.objects.get(name='Special').allowed_units, ['ratti','mg','masha'])
        result = self.client.get(reverse('medicine:search_medicine'), {'grouped': 1, 'q': 'Demo'})
        config = result.json()['medicines'][0]['variants'][0]['dose']
        self.assertEqual(config['default'], 'tsp')
        self.assertEqual(config['factors']['tsp'], '5')
        self.assertEqual(config['steps'][0], '0.5')

    def test_injection_and_dry_kadha_remain_manual(self):
        for name, unit, pack in [('Injection', 'ml', 'ml'), ('Dry Kadha', 'g', 'g')]:
            kind = MedicineType.objects.get(name=name)
            self.variant.medicine.medicine_type = kind
            self.variant.pack_unit = pack
            item = PrescriptionItem(medicine_variant=self.variant, dosage='1-0-0-0', days=7)
            with self.assertRaises(ValueError):
                item.set_quantity(unit)
            item.set_quantity(unit, '2')
            self.assertEqual(item.quantity, 2)
