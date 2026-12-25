from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import ClinicSettings


@admin.register(ClinicSettings)
class ClinicSettingsAdmin(ModelAdmin):
    list_display = ('clinic_name', 'doctor_name', 'phone', 'email', 'updated_at')
    search_fields = ('clinic_name', 'doctor_name', 'phone', 'email')
    ordering = ('-updated_at',)
    list_per_page = 50
    readonly_fields = ('updated_at',)
    fieldsets = (
        ('Clinic Info', {'fields': ('clinic_name', 'tagline', 'logo', 'address', 'city', 'state', 'pincode', 'phone', 'email', 'website')}),
        ('Doctor Info', {'fields': ('doctor_name', 'specialization', 'qualification', 'registration_no')}),
        ('Schedule Settings', {'fields': ('start_time', 'end_time', 'slot_duration', 'lunch_start', 'lunch_end', 'working_days')}),
        ('Billing Settings', {'fields': ('default_gst', 'consultation_gst', 'default_consultation_fee', 'phone_consultation_fee', 'video_consultation_fee', 'bill_prefix', 'bill_footer_note')}),
        ('System', {'fields': ('updated_at',)}),
    )

    def has_add_permission(self, request):
        return not ClinicSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False
