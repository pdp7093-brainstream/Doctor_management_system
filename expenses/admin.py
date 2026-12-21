from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import Expense, ExpenseCategory


@admin.register(ExpenseCategory)
class ExpenseCategoryAdmin(ModelAdmin):
    list_display = ('name', 'is_active', 'created_at')
    list_filter = ('is_active', 'created_at')
    search_fields = ('name',)
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50
    readonly_fields = ('created_at',)


@admin.register(Expense)
class ExpenseAdmin(ModelAdmin):
    list_display = ('title', 'category', 'amount', 'expense_date', 'status', 'created_by')
    list_filter = ('status', 'expense_date', 'category')
    search_fields = ('title', 'category__name', 'created_by__first_name', 'created_by__last_name', 'created_by__email')
    date_hierarchy = 'expense_date'
    ordering = ('-expense_date', '-pk')
    list_per_page = 50
    list_select_related = ('category', 'created_by')
    autocomplete_fields = ('category', 'created_by')
    readonly_fields = ('created_at', 'updated_at', 'approved_at', 'archived_at')
