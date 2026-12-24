from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from doctor.models import InnerMember
from .models import Expense, ExpenseCategory


@override_settings(DEBUG=True)
class ExpenseMonthTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('expense-doctor')
        InnerMember.objects.create(user=self.user, role='doctor', is_owner=True)
        self.client.force_login(self.user)
        self.category = ExpenseCategory.objects.create(name='Supplies')
        self.url = reverse('expenses:expense_list')
        self.enterContext(patch('expenses.views.timezone.localdate', return_value=date(2026, 1, 2)))

    def record(self, day, amount, **kwargs):
        return Expense.objects.create(
            created_by=self.user, category=self.category, title='Gloves',
            expense_date=day, amount=amount, **kwargs,
        )

    def test_month_boundaries_and_summary(self):
        self.record('2025-12-31', 100)
        self.record('2026-01-01', 100)
        self.record('2026-01-02', 25, paid_via='upi')
        self.record('2026-01-02', 50, is_archived=True)
        self.record('2026-02-01', 400)
        response = self.client.get(self.url)
        self.assertContains(response, 'UPI')
        self.assertContains(response, '+25.0%')
        self.assertEqual(response.context['expense_count'], 2)
        self.assertEqual(response.context['filtered_total'], 125)
        self.assertEqual(response.context['today_total'], 25)
        self.assertEqual(response.context['top']['total'], 125)
        self.assertContains(response, 'month=2025-12')
        older = self.client.get(self.url, {'month': '2025-12'})
        self.assertEqual(older.context['expense_count'], 1)
        self.assertEqual(older.context['filtered_total'], 100)
        self.assertContains(older, 'month=2026-01')
        self.assertContains(self.client.get(self.url, {'month': '2025-11'}), '0 total')

    def test_filter_and_pagination(self):
        for _ in range(21):
            self.record('2025-12-10', 10)
        self.record('2025-12-11', 50)
        response = self.client.get(self.url, {'month': '2025-12', 'to': '2025-12-10', 'page': 2})
        self.assertEqual(len(response.context['expenses']), 1)
        self.assertContains(response, '₹210.00')
        self.assertEqual(response.context['expense_count'], 21)

    def test_record_payment_method(self):
        self.assertContains(self.client.get(reverse('expenses:add_expense')), 'name="paid_via"')
        self.client.post(reverse('expenses:add_expense'), {
            'title': 'Gloves', 'category': self.category.pk, 'amount': '10',
            'expense_date': '2026-01-02', 'paid_via': 'upi',
        })
        self.assertEqual(Expense.objects.get().paid_via, 'upi')
