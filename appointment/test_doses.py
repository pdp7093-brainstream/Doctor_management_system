from datetime import time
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
        medicine = Medicine.objects.create(name='Demo', short_name='DM', medicine_type=self.kind)
        self.variant = MedicineVariant.objects.create(medicine=medicine, power='sample', stock=50,
            cost_price=1, selling_price=10, pack_size=200, pack_unit='ml')
        self.url = reverse('appointment:prescription', args=[encode_id(self.visit.pk)])

    def prescribe(self, **extra):
        data = {'variant_id[]': self.variant.pk, 'item_id[]': '', 'morning': '2', 'afternoon': '0',
                'evening': '2', 'night': '0', 'days': '15', 'meal': 'after_food', 'anupana': '',
                'medicine_notes': '', 'should_deduct[]': '0', 'complete_visit': '1',
                'dose_unit': 'tsp', 'quantity': ''}
        self.client.post(self.url, {**data, **extra})
        self.variant.refresh_from_db()

    def assert_dispensed(self, qty):
        self.assertEqual(self.rx.items.get().quantity, qty)
        self.assertEqual(BillItem.objects.get().quantity, qty)
        self.assertEqual(self.variant.stock, 50 - qty)

    def test_family_case_and_prints(self):
        from accounts.models import FamilyMember
        member = FamilyMember.objects.create(patient=self.visit.patient, name='Renu Shah', relation='Sister')
        appointment = self.visit.appointment
        appointment.family_member = member
        appointment.save()
        self.prescribe()
        hid = 'f-' + encode_id(member.pk)
        listing = self.client.get(reverse('case_files:list'), {'search': member.case_no})
        self.assertContains(listing, member.name)
        self.assertContains(listing, 'Family of')
        self.assertEqual(listing.context['patients'][0].completed_visits_count, 1)
        payload = {'visit_ids': [self.visit.pk]}
        for key, status in [(encode_id(member.patient_id), 400), (hid, 200)]:
            result = self.client.post(reverse('case_files:save', args=[key]), payload, content_type='application/json')
            self.assertEqual(result.status_code, status)
        for route, key in [('appointment:print_prescription', encode_id(self.visit.pk)),
                           ('billing:print_bill', encode_id(self.visit.pk)), ('case_files:builder', hid),
                           ('case_files:print_all', hid)]:
            response = self.client.get(reverse(route, args=[key]))
            self.assertContains(response, member.name)
            self.assertContains(response, member.case_no)

    def test_bill_stock_and_both_prints(self):
        self.prescribe()
        self.assert_dispensed(2)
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
        self.assertNotContains(self.client.get(url, {'pack': 'missing'}), 'Variants for Demo')
        self.variant.pack_size, self.variant.pack_unit = None, ''
        self.variant.save()
        self.assertContains(self.client.get(url, {'pack': 'missing'}), 'Variants for Demo')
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
                            args=[encode_id(self.variant.medicine_id)])), 'pack_size[]')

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
        data = {'name': 'Second', 'short_name': 'SC', 'medicine_type': self.kind.pk,
                'power[]': 'Demo', 'cost_price[]': '2', 'selling_price[]': '3',
                'unit[]': 'bottle', 'stock[]': '17', 'unit_per_strip[]': '',
                'mfg_date[]': '', 'exp_date[]': '', 'low_stock_alert[]': '2',
                'is_active': 'on', 'pack_size[]': '25.5', 'pack_unit[]': 'ml'}
        self.client.post(reverse('medicine:add_medicine'), data)
        variant = MedicineVariant.objects.get(medicine__short_name='SC')
        self.assertEqual(variant.pack_size, Decimal('25.5'))
        self.assertEqual(variant.pack_unit, 'ml')
        edit = reverse('medicine:edit_medicine', args=[encode_id(variant.medicine_id)])
        data.update({'variant_id[]': str(variant.pk), 'pack_size[]': '0'})
        self.client.post(edit, data)
        variant.refresh_from_db()
        self.assertEqual(variant.pack_size, Decimal('25.5'))
        data.update({'pack_size[]': '', 'pack_unit[]': ''})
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
