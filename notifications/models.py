from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction

from .mail_fields import SMTPPasswordField


class EmailLog(models.Model):
    """Every e-mail the system tried to send, with the result (for support/debugging)."""

    class Status(models.TextChoices):
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped (no address)"

    kind = models.CharField(max_length=50, db_index=True)
    recipient = models.CharField(max_length=254, blank=True)
    subject = models.CharField(max_length=255)
    status = models.CharField(max_length=10, choices=Status.choices)
    error = models.TextField(blank=True)
    appointment = models.ForeignKey(
        "appointment.Appointment", on_delete=models.SET_NULL, null=True, blank=True, related_name="emails"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.kind} → {self.recipient} ({self.status})"


class NotificationQuerySet(models.QuerySet):
    def visible(self):
        return self.filter(cleared_at=None).filter(
            models.Q(resolved_at=None) | models.Q(kind='appointment_request')
        )

    def active(self):
        return self.filter(cleared_at__isnull=True, resolved_at__isnull=True)

    def unread(self):
        return self.active().filter(read_at__isnull=True)


class Notification(models.Model):
    class Kind(models.TextChoices):
        APPOINTMENT_REQUEST = 'appointment_request', 'Appointment request'
        PATIENT_CANCELLED = 'patient_cancelled', 'Patient cancelled'
        LOW_STOCK = 'low_stock', 'Low stock'
        OUT_OF_STOCK = 'out_of_stock', 'Out of stock'
        STAFF_CREATED = 'staff_created', 'Staff account created'

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                  related_name='panel_notifications')
    appointment = models.ForeignKey('appointment.Appointment', on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='notifications')
    outcome = models.CharField(max_length=64, blank=True, default='')
    kind = models.CharField(max_length=32, choices=Kind.choices)
    title = models.CharField(max_length=200)
    body = models.TextField()
    url = models.CharField(max_length=500)
    is_important = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    cleared_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    dedupe_key = models.CharField(max_length=150, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NotificationQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['recipient', 'read_at'])]
        constraints = [
            models.UniqueConstraint(
                fields=['recipient', 'dedupe_key'],
                condition=models.Q(resolved_at__isnull=True, dedupe_key__isnull=False),
                name='unique_unresolved_notification',
            ),
        ]

    @property
    def handled_label(self):
        if not self.resolved_at or not self.outcome:
            return ''
        from django.utils.formats import date_format
        from django.utils.timezone import localtime
        return f"Handled · {self.outcome}, {date_format(localtime(self.resolved_at), 'd M g:i A')}"

    @property
    def action_label(self):
        if self.kind in (self.Kind.LOW_STOCK, self.Kind.OUT_OF_STOCK):
            return 'medicine'
        if self.kind == self.Kind.STAFF_CREATED:
            return 'staff'
        return 'appointments'


class EmailSettings(models.Model):
    smtp_host = models.CharField(max_length=255, blank=True)
    smtp_port = models.PositiveIntegerField(default=587, validators=[MinValueValidator(1), MaxValueValidator(65535)])
    use_tls = models.BooleanField(default=True, verbose_name='Use TLS')
    use_ssl = models.BooleanField(default=False, verbose_name='Use SSL')
    smtp_username = models.CharField(max_length=255, blank=True)
    smtp_password = SMTPPasswordField(blank=True, default='', editable=False)
    from_name = models.CharField(max_length=150, blank=True)
    from_email = models.EmailField(blank=True)
    reply_to = models.EmailField(blank=True)
    timeout = models.PositiveIntegerField(default=10, validators=[MinValueValidator(1)], help_text='Seconds')

    class Meta:
        verbose_name = verbose_name_plural = 'Email settings'
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name='single_email_settings'),
            models.CheckConstraint(condition=~models.Q(use_tls=True, use_ssl=True), name='email_tls_or_ssl'),
        ]

    def __str__(self):
        return 'Email settings'

    def clean(self):
        if self.use_tls and self.use_ssl:
            raise ValidationError({'use_ssl': 'Choose either TLS or SSL.'})

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        self.clear_cache()

    @classmethod
    def current(cls):
        key = 'notifications.email_settings'
        missing = object()
        config = cache.get(key, missing)
        if config is missing:
            config = cls.objects.filter(pk=1).first()
            if not transaction.get_connection().in_atomic_block:
                cache.set(key, config, timeout=60)
        return config

    @staticmethod
    def clear_cache():
        cache.delete('notifications.email_settings')
        transaction.on_commit(lambda: cache.delete('notifications.email_settings'))
