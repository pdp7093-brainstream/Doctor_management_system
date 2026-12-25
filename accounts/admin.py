from django import forms
from django.contrib import admin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.contrib.auth.models import Group, User
from django.core.paginator import Paginator
from django.db.models import Q
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from unfold.admin import ModelAdmin
from unfold.contrib.filters.admin import DropdownFilter, RangeDateFilter
from unfold.decorators import display

from .models import FamilyMember, Patient, PatientFeedback
from .services.case_numbers import validate_case_number
from appointment.models import Appointment
from billing.models import Bill


class PatientGenderFilter(DropdownFilter):
    title = 'Gender'
    parameter_name = 'gender'

    def lookups(self, request, model_admin):
        values = Patient.objects.exclude(gender__isnull=True).exclude(gender='').values_list('gender', flat=True).distinct()
        return tuple((value, value.title()) for value in values)

    def queryset(self, request, queryset):
        return queryset.filter(gender=self.value()) if self.value() else queryset


class PatientLoginStatusFilter(DropdownFilter):
    title = 'Login status'
    parameter_name = 'login_status'

    def lookups(self, request, model_admin):
        return (('active', 'Active'), ('invited', 'Invited'), ('none', 'No login'))

    def queryset(self, request, queryset):
        if self.value() == 'active':
            return queryset.exclude(user__email='').exclude(user__email__isnull=True).exclude(user__password__startswith='!')
        if self.value() == 'invited':
            return queryset.exclude(user__email='').filter(invite_sent_at__isnull=False).filter(user__password__startswith='!')
        if self.value() == 'none':
            return queryset.filter(Q(user__email='') | Q(user__email__isnull=True) | Q(invite_sent_at__isnull=True, user__password__startswith='!'))
        return queryset


class ManualCaseNumberForm(forms.ModelForm):
    def clean_case_no(self):
        return validate_case_number(self.cleaned_data['case_no'], self.instance)


@admin.register(Patient)
class PatientAdmin(ModelAdmin):
    form = ManualCaseNumberForm

    def changelist_view(self, request, extra_context=None):
        params = request.GET.copy()
        page = params.get('family_page')
        params.pop('family_page', None)
        request.GET = params
        context = dict(extra_context or {})
        admin = self.admin_site.get_model_admin(FamilyMember)
        if admin.has_view_permission(request) and '_popup' not in params:
            members, _ = admin.get_search_results(request, admin.get_queryset(request), params.get('q', ''))
            context['relatives'] = Paginator(members.select_related('patient__user'), 12).get_page(page)
        return super().changelist_view(request, context)

    list_display = ('case_number', 'full_name', 'phone', 'email', 'gender_display', 'login_state', 'created_short')
    search_fields = ('case_no', 'user__first_name', 'user__last_name', 'phone', 'user__email')
    list_filter = (PatientGenderFilter, PatientLoginStatusFilter, ('created_at', RangeDateFilter))
    list_filter_submit = True
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50
    list_select_related = ('user',)
    autocomplete_fields = ('user',)
    readonly_fields = ('created_at', 'updated_at')
    fieldsets = (
        ('Details', {'classes': ('tab',), 'fields': ('user', 'case_no', 'phone', 'address', 'dob', 'gender', 'bld_grop', 'profile_picture', 'invite_sent_at', 'created_at', 'updated_at')}),
        ('Appointments', {'classes': ('tab',), 'fields': ('appointments_inline',)}),
        ('Bills', {'classes': ('tab',), 'fields': ('bills_inline',)}),
    )

    readonly_fields = readonly_fields + ('appointments_inline', 'bills_inline')

    @display(description='Case No.')
    def case_number(self, obj):
        url = reverse('admin:accounts_patient_change', args=(obj.pk,))
        return format_html('<strong><a href="{}">{}</a></strong>', url, obj.case_no or '—')

    @admin.display(description='Name', ordering='user__first_name')
    def full_name(self, obj):
        return obj.user.get_full_name() or obj.user.email or '—'

    @admin.display(description='Email', ordering='user__email')
    def email(self, obj):
        return obj.user.email

    @display(description='Gender')
    def gender_display(self, obj):
        return (obj.gender or '-').title()

    @display(description='Login status', label={'Active': 'success', 'Invited': 'warning'})
    def login_state(self, obj):
        return {'active': 'Active', 'invited': 'Invited', 'none': 'No login'}[obj.login_status]

    @admin.display(description='Created', ordering='created_at')
    def created_short(self, obj):
        return obj.created_at.strftime('%d %b %Y') if obj.created_at else '—'

    @admin.display(description='Appointments')
    def appointments_inline(self, obj):
        rows = Appointment.objects.filter(patient=obj).select_related('family_member').order_by('-appointment_date', '-time_slot')
        if not rows.exists():
            return 'No appointments.'
        return format_html('<table><thead><tr><th>Date</th><th>Time</th><th>Patient</th><th>Status</th></tr></thead><tbody>{}</tbody></table>', format_html_join('', '<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>', ((item.appointment_date.strftime('%d %b %Y'), item.time_slot.strftime('%I:%M %p'), item.family_member.name if item.family_member else 'Self', item.get_status_display()) for item in rows)))

    @admin.display(description='Bills')
    def bills_inline(self, obj):
        rows = Bill.objects.filter(visit__patient=obj).order_by('-bill_date', '-pk')
        if not rows.exists():
            return 'No bills.'
        return format_html('<table><thead><tr><th>Bill No.</th><th>Date</th><th>Total</th><th>Status</th></tr></thead><tbody>{}</tbody></table>', format_html_join('', '<tr><td>{}</td><td>{}</td><td>₹{}</td><td>{}</td></tr>', ((item.bill_number, item.bill_date.strftime('%d %b %Y'), item.total, item.get_payment_status_display()) for item in rows)))


@admin.register(FamilyMember)
class FamilyMemberAdmin(ModelAdmin):
    form = ManualCaseNumberForm
    list_display = ('case_no', 'name', 'relation', 'patient', 'phone', 'gender', 'created_at')
    search_fields = ('case_no', 'name', 'phone', 'patient__phone', 'patient__user__first_name', 'patient__user__last_name')
    list_filter = ('gender', 'relation', 'created_at')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50
    list_select_related = ('patient__user',)
    autocomplete_fields = ('patient',)
    readonly_fields = ('created_at',)


@admin.register(PatientFeedback)
class PatientFeedbackAdmin(ModelAdmin):
    list_display = ('name', 'phone', 'email', 'rating', 'is_read', 'created_at')
    search_fields = ('name', 'phone', 'email', 'message')
    list_filter = ('rating', 'is_read', 'created_at')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50


admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class CustomUserAdmin(ModelAdmin):
    list_display = ('display_name', 'email', 'is_active', 'is_staff', 'date_joined')
    search_fields = ('first_name', 'last_name', 'email')
    list_filter = ('is_active', 'is_staff', 'date_joined')
    date_hierarchy = 'date_joined'
    ordering = ('-date_joined',)
    list_per_page = 50
    readonly_fields = ('date_joined', 'last_login')
    form = UserChangeForm
    add_form = UserCreationForm
    fieldsets = (
        (None, {'fields': ('username', 'password')}),
        ('Personal info', {'fields': ('first_name', 'last_name', 'email')}),
        ('Permissions', {'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions')}),
        ('Important dates', {'fields': ('last_login', 'date_joined')}),
    )
    add_fieldsets = (
        (None, {'classes': ('wide',), 'fields': ('username', 'email', 'password1', 'password2', 'is_active', 'is_staff')}),
    )
    filter_horizontal = ('groups', 'user_permissions')

    @admin.display(description='Name', ordering='first_name')
    def display_name(self, obj):
        return obj.get_full_name() or obj.email or '—'


@admin.register(Group)
class CustomGroupAdmin(ModelAdmin):
    list_display = ('name',)
    search_fields = ('name',)
    ordering = ('name',)
    list_per_page = 50
