from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.core.mail import EmailMessage
from django.shortcuts import redirect
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters

from unfold.admin import ModelAdmin

from .mail_backend import sender_headers
from .models import EmailLog, EmailSettings


@admin.register(EmailLog)
class EmailLogAdmin(ModelAdmin):
    list_display = ("created_at", "kind", "recipient", "status", "subject")
    list_filter = ("status", "kind")
    search_fields = ("recipient", "subject")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class EmailSettingsForm(forms.ModelForm):
    replacement = forms.CharField(
        label='Replace SMTP password', required=False, strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='Leave blank to keep the saved password.',
    )

    class Meta:
        model = EmailSettings
        fields = '__all__'

    def save(self, commit=True):
        if self.cleaned_data['replacement']:
            self.instance.smtp_password = self.cleaned_data['replacement']
        return super().save(commit=commit)


@admin.register(EmailSettings)
class EmailSettingsAdmin(ModelAdmin):
    form = EmailSettingsForm
    readonly_fields = ('password_status',)
    fieldsets = (
        ('SMTP', {'fields': ('smtp_host', 'smtp_port', 'use_tls', 'use_ssl', 'timeout',
                             'smtp_username', 'password_status', 'replacement')}),
        ('Sender', {'fields': ('from_name', 'from_email', 'reply_to')}),
    )

    @admin.display(description='SMTP password', empty_value='empty')
    def password_status(self, obj):
        return '•••• set' if obj and obj.smtp_password else None

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser and not EmailSettings.objects.exists()

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        if not request.user.is_superuser:
            raise PermissionDenied
        if EmailSettings.objects.exists():
            return redirect('admin:notifications_emailsettings_change', 1)
        return redirect('admin:notifications_emailsettings_add')

    @method_decorator(sensitive_post_parameters('replacement'))
    def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
        response = super().changeform_view(request, object_id, form_url, extra_context)
        if '_send_test' in request.POST and response.status_code == 302:
            self.send_test(request)
            return redirect('admin:notifications_emailsettings_change', 1)
        return response

    def send_test(self, request):
        if not request.user.email:
            self.message_user(request, 'Your admin account has no email address.', messages.ERROR)
            return
        config = EmailSettings.current()
        try:
            sent = EmailMessage(
                'Test email', 'Your clinic email settings are working.',
                to=[request.user.email], **sender_headers(config),
            ).send(fail_silently=False)
            if not sent:
                raise RuntimeError('No email was sent.')
        except Exception as exc:
            self.message_user(request, f'{type(exc).__name__}: {exc}', messages.ERROR)
        else:
            self.message_user(request, f'Test email sent to {request.user.email}.', messages.SUCCESS)
