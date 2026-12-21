from django.contrib import admin
from unfold.decorators import display
from unfold.admin import ModelAdmin

from .models import Appointment, LabDocument, PatientOldDocument, PatientUploadedDocument, Prescription, PrescriptionItem, Visit


class PrescriptionItemInline(admin.TabularInline):
    model = PrescriptionItem
    extra = 0
    autocomplete_fields = ('medicine_variant',)


@admin.register(Appointment)
class AppointmentAdmin(ModelAdmin):
    list_display = ('patient_name', 'appointment_date', 'time_slot', 'status_badge', 'booked_by')
    list_filter = ('status', 'appointment_date')
    search_fields = ('patient__case_no', 'patient__user__first_name', 'patient__user__last_name', 'patient__phone', 'patient__user__email', 'booked_by__email')
    date_hierarchy = 'appointment_date'
    ordering = ('-appointment_date', '-time_slot')
    list_per_page = 50
    list_select_related = ('patient__user', 'family_member', 'booked_by')
    autocomplete_fields = ('patient', 'family_member', 'doctor', 'booked_by')

    @admin.display(description='Patient', ordering='patient__user__first_name')
    def patient_name(self, obj):
        return obj.family_member.name if obj.family_member else (obj.patient.user.get_full_name() or obj.patient.user.email)

    @display(description='Status', label={'Pending': 'warning', 'Confirmed': 'info', 'Cancelled': 'danger', 'Completed': 'success', 'Missed': 'danger'})
    def status_badge(self, obj):
        return obj.get_status_display()


@admin.register(Visit)
class VisitAdmin(ModelAdmin):
    list_display = ('patient_name', 'visit_date', 'visted_status', 'doctor')
    list_filter = ('visted_status', 'created_at')
    search_fields = ('patient__case_no', 'patient__user__first_name', 'patient__user__last_name', 'patient__phone', 'patient__user__email')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50
    list_select_related = ('patient__user', 'appointment', 'doctor__user')
    autocomplete_fields = ('patient', 'doctor', 'appointment')

    @admin.display(description='Patient', ordering='patient__user__first_name')
    def patient_name(self, obj):
        return obj.patient.user.get_full_name() or obj.patient.user.email

    @admin.display(description='Date', ordering='created_at')
    def visit_date(self, obj):
        return obj.created_at


@admin.register(Prescription)
class PrescriptionAdmin(ModelAdmin):
    list_display = ('patient_name', 'created_at', 'is_stock_deducted')
    list_filter = ('is_stock_deducted', 'created_at')
    search_fields = ('visit__patient__case_no', 'visit__patient__user__first_name', 'visit__patient__user__last_name', 'visit__patient__phone', 'visit__patient__user__email')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50
    list_select_related = ('visit__patient__user',)
    autocomplete_fields = ('visit',)
    readonly_fields = ('created_at', 'updated_at')
    inlines = (PrescriptionItemInline,)

    @admin.display(description='Patient', ordering='visit__patient__user__first_name')
    def patient_name(self, obj):
        return obj.visit.patient.user.get_full_name() or obj.visit.patient.user.email


@admin.register(PrescriptionItem)
class PrescriptionItemAdmin(ModelAdmin):
    list_display = ('prescription', 'medicine_variant', 'dosage', 'sevan_kaal', 'days')
    search_fields = ('prescription__visit__patient__case_no', 'prescription__visit__patient__user__first_name', 'medicine_variant__medicine__name')
    list_filter = ('sevan_kaal', 'created_at')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50
    list_select_related = ('prescription__visit__patient__user', 'medicine_variant__medicine')
    autocomplete_fields = ('prescription', 'medicine_variant')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(LabDocument)
class LabDocumentAdmin(ModelAdmin):
    list_display = ('original_name', 'visit', 'uploaded_by', 'uploaded_at')
    list_filter = ('uploaded_at',)
    search_fields = ('original_name', 'visit__patient__case_no', 'visit__patient__user__first_name', 'visit__patient__user__last_name')
    date_hierarchy = 'uploaded_at'
    ordering = ('-uploaded_at',)
    list_per_page = 50
    list_select_related = ('visit__patient__user', 'uploaded_by')
    autocomplete_fields = ('visit', 'uploaded_by')
    readonly_fields = ('uploaded_at',)


@admin.register(PatientUploadedDocument)
class PatientUploadedDocumentAdmin(ModelAdmin):
    list_display = ('original_name', 'patient', 'family_member', 'uploaded_by', 'uploaded_at')
    list_filter = ('uploaded_at',)
    search_fields = ('original_name', 'patient__case_no', 'patient__user__first_name', 'patient__user__last_name', 'patient__phone')
    date_hierarchy = 'uploaded_at'
    ordering = ('-uploaded_at',)
    list_per_page = 50
    list_select_related = ('patient__user', 'family_member', 'uploaded_by')
    autocomplete_fields = ('patient', 'family_member', 'uploaded_by')
    readonly_fields = ('uploaded_at',)


@admin.register(PatientOldDocument)
class PatientOldDocumentAdmin(ModelAdmin):
    list_display = ('original_name', 'patient', 'family_member', 'uploaded_by', 'uploaded_at')
    list_filter = ('uploaded_at',)
    search_fields = ('original_name', 'patient__case_no', 'patient__user__first_name', 'patient__user__last_name')
    date_hierarchy = 'uploaded_at'
    ordering = ('-uploaded_at',)
    list_per_page = 50
    list_select_related = ('patient__user', 'family_member', 'uploaded_by')
    autocomplete_fields = ('patient', 'family_member', 'uploaded_by')
    readonly_fields = ('uploaded_at',)
