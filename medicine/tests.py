from io import BytesIO
from unittest.mock import patch

from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.contrib.messages.storage.cookie import CookieStorage
from django.db import IntegrityError
from django.db.models.deletion import ProtectedError
from django.core.files.uploadedfile import SimpleUploadedFile
from medicine.models import Medicine, MedicineType, MedicineVariant, Purchase, Vendor
from medicine.services.medicine_importer import (
    MissingRequiredHeaders,
    import_medicine_rows,
    import_names_only_rows,
    parse_medicine_excel,
    parse_names_only_excel,
    _generate_short_name,
)
from openpyxl import Workbook
import importlib
migration_0008 = importlib.import_module("medicine.migrations.0008_migrate_medicine_types")
OLD_DISPLAY_MAP = migration_0008.OLD_DISPLAY_MAP
SEED_TYPES = migration_0008.SEED_TYPES
migrate_forward = migration_0008.migrate_forward
from django.apps import apps


from doctor.models import InnerMember
from doctor.hashid import encode_id


class MedicineTypeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="testdoctor", password="password123")
        InnerMember.objects.create(user=self.user, role="doctor", is_owner=True)
        self.client = Client()
        self.client.login(username="testdoctor", password="password123")

    def test_data_migration_mapping_keeps_types(self):
        """Test that data migration mapping logic correctly maps old choices to MedicineType rows and seeds types."""
        # Verify old choices map to proper title/display names
        expected_mappings = {
            'tablet': 'Tablet',
            'syrup': 'Syrup',
            'injection': 'Injection',
            'capsule': 'Capsule',
            'drops': 'Drops',
            'cream': 'Cream',
        }
        for old_val, expected_display in expected_mappings.items():
            mapped = OLD_DISPLAY_MAP.get(old_val, old_val.title())
            self.assertEqual(mapped, expected_display)

        # Verify seed types list contains all required types
        required_seeds = [
            'Tablet', 'Syrup', 'Injection', 'Capsule', 'Drops', 'Cream',
            'Powder', 'Dry Kadha', 'Liquid Kadha', 'Churna', 'Vati / Gutika',
            'Kwath / Kashayam', 'Asava / Arishta', 'Ghrita', 'Taila (Oil)',
            'Bhasma', 'Avaleha', 'Guggulu', 'Arka', 'Lepa'
        ]
        for seed_name in required_seeds:
            self.assertIn(seed_name, SEED_TYPES)

        # Test executing migrate_forward function
        migrate_forward(apps, None)
        for seed_name in required_seeds:
            self.assertTrue(MedicineType.objects.filter(name=seed_name).exists())

    def _get_messages(self, response):
        cookie = response.cookies.get('messages') or self.client.cookies.get('messages')
        if cookie and cookie.value:
            storage = CookieStorage(response.wsgi_request)
            decoded = storage._decode(cookie.value)
            return [m.message for m in (decoded or [])]
        return [m.message for m in get_messages(response.wsgi_request)]

    def test_used_type_cannot_be_deleted(self):
        """Test that a MedicineType in use by any Medicine cannot be deleted."""
        med_type = MedicineType.objects.create(name="SpecialVati", sort_order=1)
        med = Medicine.objects.create(
            name="Herbal Med",
            short_name="HBM01",
            medicine_type=med_type,
        )

        # Attempt to delete via POST request
        delete_url = reverse("medicine:delete_medicine_type", kwargs={"pk": med_type.pk})
        response = self.client.post(delete_url)

        # Type should NOT be deleted
        self.assertTrue(MedicineType.objects.filter(pk=med_type.pk).exists())

        # Error message should be in messages
        messages = self._get_messages(response)
        self.assertIn("This type is used by 1 medicines. Deactivate it instead.", messages)

        # Model PROTECT should also block direct deletion
        with self.assertRaises(ProtectedError):
            med_type.delete()

        # Unused type can be deleted successfully
        unused_type = MedicineType.objects.create(name="UnusedType", sort_order=2)
        del_unused_url = reverse("medicine:delete_medicine_type", kwargs={"pk": unused_type.pk})
        response2 = self.client.post(del_unused_url)
        self.assertFalse(MedicineType.objects.filter(pk=unused_type.pk).exists())

    def test_duplicate_name_rejected(self):
        """Test that duplicate MedicineType names (case-insensitive) are rejected."""
        MedicineType.objects.create(name="TabletForm")

        # Duplicate via view POST (case-insensitive)
        url = reverse("medicine:medicine_types")
        response = self.client.post(url, {"name": "tabletform", "sort_order": "0", "is_active": "on"})
        messages = self._get_messages(response)
        self.assertIn("Medicine type 'tabletform' already exists.", messages)
        self.assertEqual(MedicineType.objects.filter(name__iexact="tabletform").count(), 1)

        # Duplicate at model level
        with self.assertRaises(IntegrityError):
            MedicineType.objects.create(name="TabletForm")


class MedicineImporterTests(TestCase):
    def _workbook(self, headers, values):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(headers)
        sheet.append(values)
        output = BytesIO()
        workbook.save(output)
        workbook.close()
        output.seek(0)
        return output

    def _upload_file(self, headers, values):
        workbook = self._workbook(headers, values)
        return SimpleUploadedFile(
            'medicines.xlsx',
            workbook.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )

    def _login_import_user(self):
        user = User.objects.create_user(username='medicine-import-doctor', password='password123')
        InnerMember.objects.create(user=user, role='doctor', is_owner=True)
        self.client.login(username='medicine-import-doctor', password='password123')

    def _row(self, short_name, name=None, packs=3):
        return {
            'row_num': 2,
            'name': name or short_name,
            'short_name': short_name,
            'type': '',
            'company': '',
            'pack_size': '100 gm',
            'unit': 'jar',
            'units_per_pack': 2,
            'cost_price': '10.00',
            'selling_price': '15.00',
            'packs': packs,
            'stock_units': packs * 2,
            'low_stock_alert': 10,
            'mfg_date': '',
            'exp_date': '',
            'status': 'Update existing',
            'reason': '',
        }

    def test_headers_match_aliases_case_insensitively_in_any_order(self):
        workbook = self._workbook(
            [' MANUFACTURER ', 'Code', 'Selling Price', 'Strength', 'Medicine Name', 'COST_PRICE', 'Medicine Type', 'Unit', 'stock_strips', 'unit_per_strip'],
            ['Ayur Care', 'ASH-01', 120, '100 gm', 'Ashwagandha Churna', 80, 'Churna', 'JAR', 5, 1],
        )

        rows = parse_medicine_excel(workbook)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['name'], 'Ashwagandha Churna')
        self.assertEqual(rows[0]['short_name'], 'ASH-01')
        self.assertEqual(rows[0]['pack_size'], '100 gm')
        self.assertEqual(rows[0]['unit'], 'jar')
        self.assertEqual(rows[0]['stock_units'], 5)

    def test_missing_required_header_lists_expected_header_row(self):
        workbook = self._workbook(
            ['name', 'short_name', 'pack_size', 'selling_price'],
            ['Ashwagandha', 'ASH-02', '100 gm', 100],
        )

        with self.assertRaises(MissingRequiredHeaders) as raised:
            parse_medicine_excel(workbook)

        self.assertIn('cost_price', str(raised.exception))
        self.assertIn('Expected header row:', str(raised.exception))

    def test_zero_selling_price_is_rejected_in_preview(self):
        workbook = self._workbook(
            ['name', 'short_name', 'pack_size', 'cost_price', 'selling_price'],
            ['Ashwagandha', 'ASH-03', '100 gm', 50, 0],
        )

        row = parse_medicine_excel(workbook)[0]

        self.assertEqual(row['status'], 'Error')
        self.assertIn('selling price 0', row['reason'])

    def test_blank_units_per_pack_treats_packs_as_stock_units(self):
        workbook = self._workbook(
            ['name', 'short_name', 'pack_size', 'cost_price', 'selling_price', 'packs', 'units_per_pack'],
            ['Ashwagandha', 'ASH-04', '100 gm', 50, 75, 4, None],
        )

        row = parse_medicine_excel(workbook)[0]

        self.assertEqual(row['status'], 'New medicine')
        self.assertIsNone(row['units_per_pack'])
        self.assertEqual(row['stock_units'], 4)

    def test_add_and_replace_stock_options(self):
        medicine = Medicine.objects.create(name='Test medicine', short_name='TEST-01')
        variant = MedicineVariant.objects.create(
            medicine=medicine,
            power='100 gm',
            cost_price=10,
            selling_price=15,
            stock=20,
        )
        row = self._row('TEST-01')

        import_medicine_rows([row], 'add')
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 26)
        import_medicine_rows([row], 'replace')
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 6)
        import_medicine_rows([row], 'keep')
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 6)

    def test_one_database_error_does_not_rollback_other_rows(self):
        first_row = self._row('ISOLATE-01')
        second_row = self._row('ISOLATE-02')
        actual_create = MedicineVariant.objects.create
        call_count = 0

        def fail_first_create(**kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise RuntimeError('simulated row failure')
            return actual_create(**kwargs)

        with patch('medicine.services.medicine_importer.MedicineVariant.objects.create', side_effect=fail_first_create):
            result = import_medicine_rows([first_row, second_row], 'add')

        self.assertEqual(result['success_count'], 1)
        self.assertEqual(len(result['error_rows']), 1)
        self.assertFalse(Medicine.objects.filter(short_name='ISOLATE-01').exists())
        self.assertTrue(Medicine.objects.filter(short_name='ISOLATE-02').exists())

    def test_import_preview_requires_confirmation_when_adding_same_file_twice(self):
        self._login_import_user()
        headers = ['name', 'short_name', 'pack_size', 'cost_price', 'selling_price', 'packs', 'units_per_pack']
        values = ['Ashwagandha Churna', 'ASH-RE', '100 gm', 50, 75, 3, 2]
        url = reverse('medicine:import_medicine')
        file_content = self._upload_file(headers, values).read()

        def same_file_upload():
            return SimpleUploadedFile(
                'medicines.xlsx',
                file_content,
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            )

        first_preview = self.client.post(url, {
            'action': 'upload',
            'stock_option': 'add',
            'excel_file': same_file_upload(),
        })
        self.assertEqual(first_preview.status_code, 200)
        self.assertFalse(Medicine.objects.filter(short_name='ASH-RE').exists())
        self.client.post(url, {'action': 'import'})
        variant = MedicineVariant.objects.get(medicine__short_name='ASH-RE')
        self.assertEqual(variant.stock, 6)

        second_preview = self.client.post(url, {
            'action': 'upload',
            'stock_option': 'add',
            'excel_file': same_file_upload(),
        })
        self.assertContains(second_preview, 'Importing again will add the stock twice.')
        blocked_import = self.client.post(url, {'action': 'import'})
        self.assertContains(blocked_import, 'I confirm adding this file again.')
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 6)

        self.client.post(url, {'action': 'import', 'confirm_duplicate': 'on'})
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 12)

    def test_names_only_client_layout_parses_sections_and_headerless_company_on_all_sheets(self):
        workbook = Workbook()
        first = workbook.active
        first.title = 'Sheet1'
        first.append(['Client inventory'])
        first.append(['S.No', 'MEDICINE NAME', None])
        first.append([None, 'CHURNA', None])
        first.append([1, 'Mahasudarshan Churana', 'KALEDA'])
        second = workbook.create_sheet('Taila')
        second.append([None, 'Medicine Name', 'Company'])
        second.append([1, 'Mahanarayan Taila', 'LOCAL'])
        output = BytesIO()
        workbook.save(output)
        workbook.close()
        output.seek(0)

        rows = parse_names_only_excel(output)

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['sheet_name'], 'Sheet1')
        self.assertEqual(rows[0]['type'], 'Churna')
        self.assertEqual(rows[0]['name'], 'Mahasudarshan Churna')
        self.assertEqual(rows[0]['company'], 'KALEDA')
        self.assertEqual(rows[0]['short_name'], 'MC')
        self.assertEqual(rows[1]['type'], 'Taila (Oil)')
        self.assertEqual(rows[1]['company'], 'LOCAL')

    def test_names_only_short_names_are_unique_and_single_word_uses_four_letters(self):
        used = set()

        self.assertEqual(_generate_short_name('Mahasudarshan Churna', used), 'MC')
        self.assertEqual(_generate_short_name('Mahanarayan Churna', used), 'MC2')
        self.assertEqual(_generate_short_name('Sunth', used), 'SUNT')

    def test_unknown_type_is_previewed_and_created_in_title_case(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(['S.No', 'MEDICINE NAME', 'TYPE', 'COMPANY'])
        sheet.append([1, 'Neeri Tablet', '  NEERI TABLET  ', 'LOCAL'])
        output = BytesIO()
        workbook.save(output)
        workbook.close()
        output.seek(0)

        rows = parse_names_only_excel(output)

        self.assertEqual(rows[0]['type'], 'Neeri Tablet')
        self.assertEqual(rows[0]['type_status'], 'New type will be created: Neeri Tablet')
        result = import_names_only_rows(rows)

        self.assertEqual(result['success_count'], 1)
        self.assertTrue(MedicineType.objects.filter(name='Neeri Tablet').exists())
        medicine = Medicine.objects.get(name='Neeri Tablet')
        self.assertEqual(medicine.medicine_type.name, 'Neeri Tablet')

    def test_names_only_duplicates_are_skipped_and_import_creates_default(self):
        Medicine.objects.create(name='Ashwagandha Churna', short_name='OLD-AS')
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = 'Sheet1'
        sheet.append(['S.No', 'MEDICINE NAME', None])
        sheet.append([1, 'Ashwagandha Churna', 'OLD'])
        sheet.append([2, 'Neem Churna', 'LOCAL'])
        sheet.append([3, 'Neem Churna', 'LOCAL'])
        output = BytesIO()
        workbook.save(output)
        workbook.close()
        output.seek(0)

        rows = parse_names_only_excel(output)

        self.assertEqual([row['status'] for row in rows], ['Already exists', 'New', 'Already exists'])
        result = import_names_only_rows(rows)
        self.assertEqual(result['success_count'], 1)
        self.assertEqual(Medicine.objects.filter(name__iexact='Neem Churna').count(), 1)
        neem = Medicine.objects.get(name__iexact='Neem Churna')
        self.assertEqual(neem.variants.get().stock, 0)

    def test_unpriced_medicine_is_flagged_in_store_and_grouped_search(self):
        self._login_import_user()
        incomplete = Medicine.objects.create(name='Sunth', short_name='SUNT')

        store_response = self.client.get(reverse('medicine:manage_medicine'))
        self.assertContains(store_response, "Price not set")
        self.assertNotContains(store_response, "Click to view variants")
        self.assertContains(store_response, '<option value="incomplete">Incomplete</option>', html=True)
        self.assertNotContains(store_response, 'Incomplete (1)')

        filtered_response = self.client.get(reverse('medicine:manage_medicine'), {'pack': 'incomplete'})
        self.assertEqual(
            [variant.medicine_id for variant in filtered_response.context['medicines'].object_list],
            [incomplete.pk],
        )

        search_response = self.client.get(
            reverse('medicine:search_medicine'),
            {'q': 'Sunth', 'grouped': '1'},
        )
        medicine_result = search_response.json()['medicines'][0]
        self.assertEqual(medicine_result['id'], incomplete.pk)
        self.assertTrue(medicine_result['price_not_set'])
        self.assertEqual(medicine_result['variants'][0]['id'], incomplete.variants.get().pk)

    def test_manage_medicine_filters_and_query_context(self):
        self._login_import_user()
        med_type = MedicineType.objects.create(name='Filter type')
        in_stock = Medicine.objects.create(
            name='In stock medicine', short_name='IN-STOCK', medicine_type=med_type,
            company='Filter Co', is_active=True,
        )
        low_stock = Medicine.objects.create(name='Low stock medicine', short_name='LOW-STOCK')
        out_of_stock = Medicine.objects.create(name='Out of stock medicine', short_name='OUT-STOCK')
        for medicine, stock in ((in_stock, 20), (low_stock, 5), (out_of_stock, 0)):
            medicine.variants.update(
                power='1 pack', cost_price=10, selling_price=15,
                stock=stock, low_stock_alert=10,
            )

        url = reverse('medicine:manage_medicine')
        response = self.client.get(url, {
            'type': str(med_type.pk), 'company': 'Filter Co', 'pack': 'complete',
            'stock': 'in_stock', 'status': 'active',
        })
        self.assertEqual(
            [variant.medicine_id for variant in response.context['medicines'].object_list],
            [in_stock.pk],
        )
        self.assertEqual(response.context['active_filter_count'], 5)
        self.assertIn('type=', response.context['pagination_query'])
        self.assertIn('company=Filter+Co', response.context['pagination_query'])

        for stock_filter, expected in (
            ('low', low_stock), ('out', out_of_stock),
        ):
            stock_response = self.client.get(url, {'stock': stock_filter})
            self.assertEqual(
                [variant.medicine_id for variant in stock_response.context['medicines'].object_list],
                [expected.pk],
            )

    def test_manage_medicine_searches_type_and_company_with_tabs_and_type_filter(self):
        self._login_import_user()
        med_type, _ = MedicineType.objects.get_or_create(name='Liquid Kadha')
        medicine = Medicine.objects.create(
            name='Ayurvedic Decoction', short_name='AYU-DEC', medicine_type=med_type,
            company='Herbal Co',
        )
        for power, stock in (('500 ml', 5), ('1 L', 0)):
            MedicineVariant.objects.create(
                medicine=medicine, power=power, cost_price=10, selling_price=15,
                stock=stock, low_stock_alert=10,
            )

        url = reverse('medicine:manage_medicine')
        variant_ids = list(medicine.variants.values_list('pk', flat=True))
        type_search = self.client.get(url, {'search': 'Liquid Kadha'})
        self.assertCountEqual(
            [item.pk for item in type_search.context['medicines'].object_list],
            variant_ids,
        )
        self.assertEqual(type_search.context['medicine_types'].get(pk=med_type.pk).medicine_count, 1)

        company_search = self.client.get(url, {'search': 'herbal'})
        self.assertCountEqual(
            [item.pk for item in company_search.context['medicines'].object_list],
            variant_ids,
        )

        combined = self.client.get(url, {
            'search': 'Liquid Kadha', 'type': str(med_type.pk), 'company': 'Herbal Co',
            'stock_tab': 'low', 'page': 1,
        })
        self.assertCountEqual(
            [item.pk for item in combined.context['medicines'].object_list],
            variant_ids,
        )
        self.assertEqual(combined.context['medicine_tab_counts']['all'], len(variant_ids))
        self.assertContains(combined, f'{len(variant_ids)} total')
        content = combined.content.decode()
        self.assertIn('name="stock_tab" value="low"', content)
        self.assertIn('Search: Liquid Kadha', content)
        self.assertIn('Tab: Low stock', content)
        self.assertContains(combined, f'<option value="{med_type.pk}" selected>Liquid Kadha (1)</option>', html=True)
        self.assertContains(combined, '<option value="Herbal Co" selected>Herbal Co</option>', html=True)
        self.assertIn(f'type={med_type.pk}', content)
        self.assertIn(f'type={med_type.pk}', combined.context['stock_tab_urls']['all'])
        self.assertContains(
            combined,
            f'<a class="medicine-type-pill" href="?search=Liquid+Kadha&amp;type={med_type.pk}&amp;company=Herbal+Co&amp;stock_tab=low">Liquid Kadha</a>',
            html=True,
        )
        chips = {chip['label']: chip['url'] for chip in combined.context['filter_chips']}
        self.assertNotIn('search=', chips['Search: Liquid Kadha'])
        self.assertIn(f'type={med_type.pk}', chips['Search: Liquid Kadha'])
        self.assertNotIn('stock_tab=', chips['Tab: Low stock'])

    def test_flat_add_edit_and_validation(self):
        self._login_import_user()
        add = reverse("medicine:add_medicine")
        response = self.client.get(add)
        self.assertContains(response, "Comes in", count=1)
        self.assertNotContains(response, "Add Variant")
        data = dict(name="Demo", medicine_type=MedicineType.objects.first().pk, unit="bottle",
                    cost_price=3, selling_price=2, stock=20, low_stock_alert=2, pack_size=200, pack_unit="ml")
        self.assertContains(self.client.post(add, data), "positive price")
        data["free_sample"] = "on"
        self.assertEqual(self.client.post(add, data).status_code, 302)
        medicine = Medicine.objects.get(name="Demo")
        record = medicine.variants.get()
        self.assertEqual((record.power, record.stock, record.free_sample), ("", 20, True))
        self.assertEqual(record.stock_label, "20 bottles (200 ml each)")
        self.assertContains(self.client.get(reverse("medicine:manage_medicine")), record.stock_label)
        restock = self.client.get(reverse("medicine:restock", args=[record.pk]))
        self.assertContains(restock, "How many bottles arrived?")
        self.assertContains(restock, 'data-current="20"')
        medicine.save()
        edit = reverse("medicine:edit_medicine", args=[encode_id(medicine.pk)])
        data.update(power="650mg", stock=8, unit="strip", pack_size=10, pack_unit="tab")
        self.assertEqual(self.client.post(edit, data).status_code, 302)
        updated = medicine.variants.get()
        self.assertEqual(updated.stock_label, "8 strips (10 tab each)")
        self.assertEqual((updated.pk, updated.power, updated.stock), (record.pk, "650mg", 8))

    def test_edit_legacy_strength_preserves_other_records(self):
        self._login_import_user()
        med = Medicine.objects.create(name="Legacy", short_name="LG")
        original = med.variants.get()
        second = med.variants.create(power="5mg", cost_price=2, selling_price=4, stock=5)
        edit = reverse("medicine:edit_medicine", args=[encode_id(med.pk)]) + f"?entry={second.pk}"
        self.client.post(edit, dict(name=med.name, medicine_type=MedicineType.objects.first().pk, power="6mg", cost_price=2,
                                   selling_price=4, stock=8, low_stock_alert=2))
        self.assertEqual(list(med.variants.order_by("pk").values_list("pk", "stock")),
                         [(original.pk, 0), (second.pk, 8)])


class PurchaseRowValidationTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username="purchase-validation", password="password123")
        InnerMember.objects.create(user=user, role="doctor", is_owner=True)
        self.client = Client()
        self.client.login(username="purchase-validation", password="password123")
        self.vendor = Vendor.objects.create(name="Validation Vendor")
        medicine = Medicine.objects.create(name="Validation Medicine", short_name="VAL-MED")
        self.variant = MedicineVariant.objects.create(
            medicine=medicine,
            power="1 pack",
            cost_price=10,
            selling_price=15,
            unit_per_strip=10,
        )
        self.url = reverse("medicine:add_purchase")

    def test_restock_receives_stock_units_and_resolves_both_roles(self):
        from notifications.models import Notification

        desk = User.objects.create_user('restock-desk')
        InnerMember.objects.create(user=desk, role='biller')
        self.variant.stock = 15
        self.variant.save()
        self.variant.stock = 0
        self.variant.selling_price = 0
        self.variant.save()
        link = reverse('medicine:manage_medicine') + f'?restock={self.variant.pk}'
        notices = Notification.objects.filter(kind='out_of_stock', url=link)
        self.assertEqual(notices.unread().count(), 2)
        self.client.force_login(desk)
        self.assertContains(self.client.get(link), f'data-restock="{self.variant.pk}"')
        url = reverse('medicine:restock', args=[self.variant.pk])
        self.assertContains(self.client.get(url), 'Selling price is ₹0')
        data = {'quantity': 20, 'cost_price': '12.50', 'batch_no': 'RX-42',
                'expiry_date': '2030-12-31', 'expected_stock': 0}
        response = self.client.post(url, data)
        self.assertEqual(response.json()['message'], 'Validation Medicine 1 pack restocked: 0 → 20')
        self.variant.refresh_from_db()
        self.assertEqual(self.variant.stock, 20)
        self.assertEqual(self.variant.unit_per_strip, 10)
        self.assertIsNone(self.variant.low_stock_alert_sent_at)
        self.assertEqual(notices.filter(resolved_at__isnull=False).count(), 2)
        purchase = Purchase.objects.get(status='received', vendor=None)
        self.assertEqual(purchase.total_amount, 250)
        item = purchase.items.get()
        self.assertEqual(item.total_units, 20)
        self.assertEqual(item.batch_no, 'RX-42')
        self.assertEqual(item.expiry_date.isoformat(), '2030-12-31')
        self.assertEqual(self.client.post(url, data).status_code, 400)
        self.assertEqual(Purchase.objects.count(), 1)

    def test_restock_validation_and_optional_vendor(self):
        url = reverse('medicine:restock', args=[self.variant.pk])
        for quantity in ('', '0', '-2', '2.5'):
            self.assertEqual(self.client.post(url, {'quantity': quantity}).status_code, 400)
        self.assertFalse(Purchase.objects.exists())
        self.client.post(url, {'quantity': 7, 'vendor': self.vendor.pk})
        receipt = Purchase.objects.get()
        self.assertEqual(receipt.vendor, self.vendor)
        self.assertEqual(receipt.total_amount, 70)

    def test_standard_receipt_still_converts_packs_once(self):
        from doctor.hashid import encode_id
        purchase = Purchase.objects.create(vendor=self.vendor)
        item = purchase.items.create(medicine_variant=self.variant, quantity_strips=3, unit_per_strip=10)
        url = reverse('medicine:receive_purchase', args=[encode_id(purchase.pk)])
        data = {'item_id[]': item.pk, 'received_quantity_strips[]': 3, 'strip_price[]': 100,
                'tax_percent[]': 10, 'discount_amount[]': 30, 'mfg_date[]': '', 'exp_date[]': ''}
        for _ in range(2):
            self.client.post(url, data)
        purchase.refresh_from_db()
        self.variant.refresh_from_db()
        self.assertEqual(purchase.total_amount, 300)
        self.assertEqual(self.variant.stock, 30)
        self.assertEqual(self.variant.cost_price, 10)

    def _post_rows(self, variant_ids, quantities):
        row_count = len(variant_ids)
        return self.client.post(self.url, {
            "vendor": self.vendor.pk,
            "variant_id[]": variant_ids,
            "quantity_strips[]": quantities,
            "unit_per_strip[]": ["1"] * row_count,
            "strip_price[]": ["0"] * row_count,
            "tax_percent[]": ["0"] * row_count,
            "discount_amount[]": ["0"] * row_count,
        })

    def test_added_row_without_medicine_shows_validation_error(self):
        response = self._post_rows([str(self.variant.pk), ""], ["1", ""])

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url)
        self.assertIn(
            "Please select a medicine for every item.",
            [str(message) for message in get_messages(response.wsgi_request)],
        )
        self.assertFalse(Purchase.objects.exists())

    def test_added_row_without_quantity_shows_validation_error(self):
        response = self._post_rows([str(self.variant.pk)], [""])

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url)
        self.assertIn(
            "Enter at least 1 pack for every selected medicine.",
            [str(message) for message in get_messages(response.wsgi_request)],
        )
        self.assertFalse(Purchase.objects.exists())



class PurchaseBillTests(TestCase):
    def setUp(self):
        user = User.objects.create_user('purchase-doctor')
        InnerMember.objects.create(user=user, role='doctor', is_owner=True)
        self.client.force_login(user)
        medicine = Medicine.objects.create(name='Powder', short_name='POW')
        self.variant = medicine.variants.get()
        self.variant.unit = 'jar'
        self.variant.pack_size = 100
        self.variant.pack_unit = 'g'
        self.variant.save()
        self.url = reverse('medicine:add_purchase')
        self.data = {
            'vendor': Vendor.objects.create(name='Vendor').pk, 'invoice_no': 'B-123',
            'invoice_date': '2026-12-12', 'variant_id[]': self.variant.pk,
            'bought_unit[]': 'pack', 'quantity_strips[]': '3', 'strip_price[]': '100',
            'tax_percent[]': '5', 'selling_price[]': '140', 'batch_no[]': 'Batch A',
            'mfg_date[]': '2026-06-01', 'expiry_date[]': '2027-12-15',
        }

    def test_packs_edit_and_delete(self):
        from doctor.hashid import encode_id
        self.assertContains(self.client.get(self.url), 'Save Purchase')
        self.assertEqual(self.client.post(self.url, self.data).status_code, 302)
        bill = Purchase.objects.get()
        self.variant.refresh_from_db()
        self.assertEqual((self.variant.stock_qty_base, self.variant.stock), (300, 3))
        self.assertEqual((self.variant.cost_price, self.variant.selling_price), (105, 140))
        self.assertEqual(bill.total_amount, 315)
        self.assertEqual(bill.items.get().batch_no, 'Batch A')
        key = encode_id(bill.pk)
        edit = reverse('medicine:edit_purchase', args=[key])
        self.assertContains(self.client.get(edit), 'B-123')
        self.variant.stock_qty_base -= 25
        self.variant.save(update_fields=['stock_qty_base'])
        for _ in range(2):
            self.client.post(edit, {**self.data, 'quantity_strips[]': '5'})
            self.variant.refresh_from_db()
            self.assertEqual(self.variant.stock_qty_base, 475)
        bill.refresh_from_db()
        self.assertEqual(bill.total_amount, 525)
        delete = reverse('medicine:delete_purchase', args=[key])
        self.client.post(delete)
        self.assertTrue(Purchase.objects.exists())
        self.variant.stock_qty_base += 100
        self.variant.save(update_fields=['stock_qty_base'])
        self.client.post(delete)
        self.assertFalse(Purchase.objects.exists())
        self.variant.refresh_from_db()
        self.assertEqual(self.variant.stock_qty_base, 75)

    def test_bulk_price_stock_and_lookup(self):
        self.client.post(self.url, {**self.data, 'bought_unit[]': 'kg', 'quantity_strips[]': '5',
                                    'strip_price[]': '400', 'tax_percent[]': '12'})
        self.variant.refresh_from_db()
        self.assertEqual((self.variant.stock_qty_base, self.variant.stock), (5000, 50))
        self.assertEqual(Purchase.objects.get().total_amount, 2240)
        options = self.client.get(reverse('medicine:purchase_medicines'), {'q': 'Powder'}).json()['options']
        self.assertEqual(options[0]['bulk'], '400.00')
        self.assertEqual(options[0]['price'], '40.00')

    def test_quick_add_and_liquid(self):
        from decimal import Decimal
        kind = MedicineType.objects.create(name='Test oil')
        result = self.client.post(reverse('medicine:purchase_medicines'), {
            'name': 'Oil', 'medicine_type': kind.pk, 'pack': 'bottle', 'pack_unit': 'ml', 'pack_size': '200',
        }).json()
        self.client.post(self.url, {**self.data, 'variant_id[]': result['id'], 'bought_unit[]': 'ml',
                                    'quantity_strips[]': '350', 'strip_price[]': '125.55'})
        variant = MedicineVariant.objects.get(pk=result['id'])
        self.assertEqual(variant.stock_qty_base, 350)
        self.assertEqual(variant.stock, Decimal('1.75'))
        self.assertEqual(Purchase.objects.get().total_amount, Decimal('46.14'))

    def test_bill_upload_and_multiple_rows(self):
        from tempfile import TemporaryDirectory
        from django.test import override_settings
        other = Medicine.objects.create(name='Oil', short_name='OIL').variants.get()
        data = {key: [value, value] if key.endswith('[]') else value for key, value in self.data.items()}
        data['variant_id[]'][1] = other.pk
        data['tax_percent[]'][1] = '18'
        data['bill'] = SimpleUploadedFile('invoice.pdf', b'%PDF-1.4\n%%EOF', 'application/pdf')
        with TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            response = self.client.post(self.url, data)
            bill = Purchase.objects.get()
            self.assertEqual(bill.total_amount, 669)
            self.assertEqual(bill.date.isoformat(), '2026-12-12')
            self.assertTrue(bill.bill.storage.exists(bill.bill.name))
            for url in [response.url, reverse('medicine:purchase_list')]:
                page = self.client.get(url)
                self.assertContains(page, bill.bill.url)
                self.assertContains(page, 'B-123')
