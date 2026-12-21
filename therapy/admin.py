from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import PrescriptionTherapy, Therapy, TherapyBillItem, TherapySession


@admin.register(Therapy)
class TherapyAdmin(ModelAdmin):
    list_display = ('name', 'duration_minutes', 'price_per_session', 'is_active', 'sort_order', 'created_at')
    list_filter = ('is_active', 'created_at')
    search_fields = ('name', 'description')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50
    readonly_fields = ('created_at',)


@admin.register(PrescriptionTherapy)
class PrescriptionTherapyAdmin(ModelAdmin):
    list_display = ('therapy', 'patient_name', 'status', 'sessions', 'frequency', 'start_date')
    list_filter = ('status', 'frequency', 'start_date')
    search_fields = ('therapy__name', 'prescription__visit__patient__case_no', 'prescription__visit__patient__user__first_name', 'prescription__visit__patient__user__last_name')
    date_hierarchy = 'start_date'
    ordering = ('-start_date', '-created_at')
    list_per_page = 50
    list_select_related = ('therapy', 'prescription__visit__patient__user')
    autocomplete_fields = ('prescription', 'therapy', 'package_billed')
    readonly_fields = ('created_at', 'updated_at')

    @admin.display(description='Patient', ordering='prescription__visit__patient__user__first_name')
    def patient_name(self, obj):
        patient = obj.prescription.visit.patient
        return patient.user.get_full_name() or patient.user.email


@admin.register(TherapySession)
class TherapySessionAdmin(ModelAdmin):
    list_display = ('prescription_therapy', 'session_no', 'date', 'status', 'done_by', 'bill')
    list_filter = ('status', 'date')
    search_fields = ('prescription_therapy__therapy__name', 'prescription_therapy__prescription__visit__patient__case_no', 'prescription_therapy__prescription__visit__patient__user__first_name')
    date_hierarchy = 'date'
    ordering = ('-date', '-pk')
    list_per_page = 50
    list_select_related = ('prescription_therapy__therapy', 'done_by__user', 'bill')
    autocomplete_fields = ('prescription_therapy', 'done_by', 'bill')
    readonly_fields = ('created_at',)


@admin.register(TherapyBillItem)
class TherapyBillItemAdmin(ModelAdmin):
    list_display = ('therapy_name', 'billing_type', 'sessions', 'amount', 'bill')
    list_filter = ('billing_type', 'created_at')
    search_fields = ('therapy_name', 'bill__bill_number')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50
    list_select_related = ('bill', 'prescription_therapy')
    autocomplete_fields = ('bill', 'prescription_therapy')
    readonly_fields = ('created_at',)
