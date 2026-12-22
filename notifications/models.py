from django.conf import settings
from django.db import models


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
    def action_label(self):
        if self.kind in (self.Kind.LOW_STOCK, self.Kind.OUT_OF_STOCK):
            return 'medicine'
        if self.kind == self.Kind.STAFF_CREATED:
            return 'staff'
        return 'appointments'
