import json
from django import forms
from django.contrib import admin
from django.conf import settings
from django.db.models import Sum, F
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from unfold.decorators import display
from unfold.admin import ModelAdmin

from appointment.models import Appointment
from accounts.models import Patient
from billing.models import Bill
from medicine.models import MedicineVariant
from notifications.emails import staff_invite
from .models import DoctorLeave, HelpTopic, HelpTopicTranslation, InnerMember


def admin_environment(request):
    if settings.DEBUG:
        return ['LOCAL', 'info']
    return ['LIVE', 'danger']


def dashboard_callback(request, context):
    today = timezone.localdate()
    unpaid_bills = Bill.objects.filter(payment_status='unpaid')
    unpaid_total = unpaid_bills.aggregate(total=Sum('total'))['total'] or 0
    low_stock = MedicineVariant.objects.filter(stock__lte=F('low_stock_alert'))
    today_appointments = Appointment.objects.filter(
        appointment_date=today,
        is_archived=False,
    ).select_related('patient__user', 'family_member').order_by('time_slot')
    cards = [
        {
            'title': 'Today',
            'value': today_appointments.count(),
            'link': f"{reverse('admin:appointment_appointment_changelist')}?appointment_date={today.isoformat()}",
            'icon': 'calendar_today',
        },
        {
            'title': 'Requests',
            'value': Appointment.objects.filter(status='pending', is_archived=False).count(),
            'link': f"{reverse('admin:appointment_appointment_changelist')}?status=pending",
            'icon': 'pending_actions',
        },
        {
            'title': 'Patients',
            'value': Patient.objects.count(),
            'link': reverse('admin:accounts_patient_changelist'),
            'icon': 'personal_injury',
        },
        {
            'title': 'Unpaid',
            'value': f"₹{number_format(unpaid_total, decimal_pos=2)}",
            'detail': f"{unpaid_bills.count()} bills",
            'link': f"{reverse('admin:billing_bill_changelist')}?payment_status=unpaid",
            'icon': 'receipt_long',
        },
        {
            'title': 'Low stock',
            'value': low_stock.count(),
            'link': f"{reverse('admin:medicine_medicinevariant_changelist')}?low_stock=1",
            'icon': 'warning',
        },
    ]
    context['kpi_cards'] = cards
    context['today_appointment_rows'] = [
        {
            'time': item.time_slot.strftime('%I:%M %p'),
            'patient': item.family_member.name if item.family_member else (item.patient.user.get_full_name() or item.patient.user.email or 'Patient'),
            'case_no': (item.family_member or item.patient).case_no,
            'status': item.get_status_display(),
            'status_class': {
                'pending': 'bg-amber-50 text-amber-700 dark:bg-amber-400/10 dark:text-amber-300',
                'confirmed': 'bg-blue-50 text-blue-700 dark:bg-blue-400/10 dark:text-blue-300',
                'cancelled': 'bg-red-50 text-red-700 dark:bg-red-400/10 dark:text-red-300',
                'completed': 'bg-green-50 text-green-700 dark:bg-green-400/10 dark:text-green-300',
                'missed': 'bg-red-50 text-red-700 dark:bg-red-400/10 dark:text-red-300',
            }.get(item.status, 'bg-base-100 text-font-default-light dark:bg-base-800 dark:text-font-default-dark'),
        }
        for item in today_appointments[:10]
    ]
    context['today_appointments_link'] = f"{reverse('admin:appointment_appointment_changelist')}?appointment_date={today.isoformat()}"
    context['quick_actions'] = [
        {'title': 'Add patient', 'icon': 'person_add', 'link': reverse('admin:accounts_patient_add')},
        {'title': 'Add appointment', 'icon': 'event_available', 'link': reverse('admin:appointment_appointment_add')},
        {'title': 'Add medicine', 'icon': 'medication', 'link': reverse('admin:medicine_medicine_add')},
        {'title': 'Clinic settings', 'icon': 'settings', 'link': reverse('admin:clinic_clinicsettings_changelist')},
    ]
    return context


@admin.register(InnerMember)
class InnerMemberAdmin(ModelAdmin):
    list_display = ('name', 'email', 'role', 'is_active')
    list_filter = ('role', 'user__is_active')
    search_fields = ('user__first_name', 'user__last_name', 'user__email', 'phone')
    ordering = ('-user__date_joined',)
    list_per_page = 50
    list_select_related = ('user',)
    autocomplete_fields = ('user', 'doctor')

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not change and obj.user.is_active:
            staff_invite(obj.user)

    @admin.display(description='Name', ordering='user__first_name')
    def name(self, obj):
        return obj.user.get_full_name() or obj.user.email

    @admin.display(description='Email', ordering='user__email')
    def email(self, obj):
        return obj.user.email

    @admin.display(boolean=True, description='Active', ordering='user__is_active')
    def is_active(self, obj):
        return obj.user.is_active


@admin.register(DoctorLeave)
class DoctorLeaveAdmin(ModelAdmin):
    list_display = ('doctor', 'date', 'leave_type')
    list_filter = ('leave_type', 'date')
    search_fields = ('doctor__user__first_name', 'doctor__user__last_name', 'doctor__user__email')
    date_hierarchy = 'date'
    ordering = ('-date',)
    list_per_page = 50
    list_select_related = ('doctor__user',)
    autocomplete_fields = ('doctor',)


class HelpTopicAdminForm(forms.ModelForm):
    page_url_names = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={'rows': 2, 'placeholder': 'doctor:dashboard, case_files:builder'}),
        help_text='Comma/newline-separated URL names or JSON list (e.g. ["doctor:dashboard"]).',
    )

    class Meta:
        model = HelpTopic
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        initial_val = self.initial.get('page_url_names')
        if isinstance(initial_val, list):
            self.initial['page_url_names'] = ', '.join(str(x) for x in initial_val)

    def clean_page_url_names(self):
        raw = (self.cleaned_data.get('page_url_names') or '').strip()
        if not raw:
            return []
        if raw.startswith('['):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            except json.JSONDecodeError as exc:
                raise forms.ValidationError(f'Invalid JSON list: {exc}')
        parts = [p.strip() for chunk in raw.splitlines() for p in chunk.split(',')]
        return [p for p in parts if p]


@admin.register(HelpTopic)
class HelpTopicAdmin(ModelAdmin):
    class TranslationInline(admin.TabularInline):
        model = HelpTopicTranslation
        extra = 0
        fields = ('lang', 'title', 'summary', 'body')

    form = HelpTopicAdminForm
    inlines = (TranslationInline,)
    list_display = ('title', 'key', 'area', 'roles', 'order', 'is_active')
    list_filter = ('area', 'roles', 'is_active')
    list_editable = ('order', 'is_active')
    search_fields = ('key', 'title', 'summary', 'body')
    ordering = ('order', 'title')
    readonly_fields = ('body_preview', 'created_at', 'updated_at')
    fieldsets = (
        (None, {
            'fields': ('key', 'title', 'area', 'roles', 'order', 'is_active'),
        }),
        ('Targeting & Summary', {
            'fields': ('page_url_names', 'summary'),
        }),
        ('Content', {
            'fields': ('body', 'body_preview'),
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',),
        }),
    )

    @admin.display(description='Preview')
    def body_preview(self, obj):
        if not obj or not obj.body:
            return 'Save or enter content to see a formatted preview.'
        rendered = obj.render_body()
        styles = (
            '<style>'
            '.admin-help-preview{background:#fcfcf9;border:1px solid #d9e2da;border-radius:14px;padding:18px 20px;font-size:15px;line-height:1.65;color:#1e2b21;max-width:720px;}'
            '.admin-help-preview .help-heading{color:#015315;margin:14px 0 8px;font-weight:700;}'
            '.admin-help-preview .help-steps{list-style:none;padding:0;margin:10px 0 14px;}'
            '.admin-help-preview .help-steps li{display:flex;gap:10px;align-items:flex-start;margin-bottom:8px;}'
            '.admin-help-preview .help-step-num{flex:0 0 24px;height:24px;border-radius:999px;background:#015315;color:#fff;font-size:12px;font-weight:700;display:inline-flex;align-items:center;justify-content:center;margin-top:2px;}'
            '.admin-help-preview .help-callout{display:flex;gap:10px;padding:12px 14px;border-radius:12px;margin:12px 0;border:1px solid transparent;}'
            '.admin-help-preview .help-callout-tip{background:#eef7f0;border-color:#b8dec0;color:#0f461d;}'
            '.admin-help-preview .help-callout-warning{background:#fff7e8;border-color:#f3d293;color:#7a4d05;}'
            '.admin-help-preview .help-callout-label{display:block;font-size:12px;text-transform:uppercase;letter-spacing:.04em;margin-bottom:2px;}'
            '.admin-help-preview code{background:#edf2ee;padding:1px 6px;border-radius:6px;font-size:13px;}'
            '</style>'
        )
        return format_html('{0}<div class="admin-help-preview">{1}</div>', mark_safe(styles), mark_safe(rendered))

