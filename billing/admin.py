from django.contrib import admin
from unfold.admin import ModelAdmin
from unfold.decorators import display

from .models import Bill, BillItem, BillSequence, PaymentSettings
from .payment_settings import can_manage_payments


class BillItemInline(admin.TabularInline):
    model = BillItem
    extra = 0
    autocomplete_fields = ('medicine_variant',)


@admin.register(Bill)
class BillAdmin(ModelAdmin):
    list_display = ('bill_number', 'patient_name', 'total', 'payment_status_badge', 'bill_date')
    list_filter = ('payment_status', 'bill_date')
    search_fields = ('bill_number', 'visit__patient__case_no', 'visit__patient__user__first_name', 'visit__patient__user__last_name', 'visit__patient__phone', 'visit__patient__user__email')
    date_hierarchy = 'bill_date'
    ordering = ('-bill_date', '-pk')
    list_per_page = 50
    list_select_related = ('visit__patient__user',)
    autocomplete_fields = ('visit', 'parent_bill')
    readonly_fields = ('bill_number', 'bill_date', 'created_at', 'updated_at', 'payment_status',
                       'payment_method', 'payment_ref', 'collected_by', 'paid_at', 'gst_amount', 'total')
    inlines = (BillItemInline,)

    @admin.display(description='Patient', ordering='visit__patient__user__first_name')
    def patient_name(self, obj):
        return obj.visit.patient.user.get_full_name() or obj.visit.patient.user.email

    @display(description='Payment status', label={'Paid': 'success', 'Unpaid': 'danger', 'Partial': 'warning'})
    def payment_status_badge(self, obj):
        return obj.get_payment_status_display()


@admin.register(BillItem)
class BillItemAdmin(ModelAdmin):
    list_display = ('bill', 'medicine_name', 'power', 'quantity', 'unit_price', 'total_price')
    search_fields = ('bill__bill_number', 'medicine_name', 'power')
    list_filter = ('bill__bill_date',)
    date_hierarchy = 'bill__bill_date'
    ordering = ('-bill__bill_date', '-pk')
    list_per_page = 50
    list_select_related = ('bill', 'medicine_variant')
    autocomplete_fields = ('bill', 'medicine_variant')


@admin.register(BillSequence)
class BillSequenceAdmin(ModelAdmin):
    list_display = ('name', 'last_number', 'updated_at')
    readonly_fields = ('updated_at',)
    list_per_page = 50


@admin.register(PaymentSettings)
class PaymentSettingsAdmin(ModelAdmin):
    list_display = ('__str__', 'payee_name', 'upi_id', 'accept_cash', 'accept_upi')

    def has_view_permission(self, request, obj=None):
        return can_manage_payments(request.user) and super().has_view_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return can_manage_payments(request.user) and super().has_change_permission(request, obj)

    def has_add_permission(self, request):
        return (can_manage_payments(request.user) and super().has_add_permission(request)
                and not PaymentSettings.objects.exists())

    def has_delete_permission(self, request, obj=None):
        return False
