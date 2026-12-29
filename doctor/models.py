from django.db import models, transaction
from django.contrib.auth.models import User
from appointment.upload_paths import staff_profile_picture_upload_path
# Create your models here.

class InnerMember(models.Model):
    HELP_LANGUAGE_CHOICES = (('hinglish', 'Hinglish'), ('hi', 'Hindi'), ('gu', 'Gujarati'), ('en', 'English'))
    ROLE_CHOICES = (
        ('doctor', 'doctor'),
        ('biller', 'biller'),
       
    )
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    is_owner = models.BooleanField(default=False, help_text='Clinic owner / main doctor — only they can view Clinic Settings')
    is_default_doctor = models.BooleanField(default=False)
    phone  = models.CharField(max_length=15, blank=True, default='') 
    profile_picture = models.ImageField(upload_to=staff_profile_picture_upload_path, blank=True, null=True)
    help_language = models.CharField(max_length=12, choices=HELP_LANGUAGE_CHOICES, default='hinglish')

    doctor = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='staff'
    )

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        if self.role != 'doctor' and self.is_default_doctor:
            self.is_default_doctor = False
            if update_fields is not None:
                kwargs['update_fields'] = set(update_fields) | {'is_default_doctor'}

        if self.is_default_doctor:
            if update_fields is not None:
                kwargs['update_fields'] = set(update_fields) | {'is_default_doctor'}
            with transaction.atomic():
                type(self).objects.exclude(pk=self.pk).filter(is_default_doctor=True).update(
                    is_default_doctor=False
                )
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)

    def get_full_name(self):
        return f"{self.user.first_name} {self.user.last_name}"

    def __str__(self):
        return self.user.username

class DoctorLeave(models.Model):
    LEAVE_CHOICES = [
        ('first_half', 'First Half'),
        ('second_half', 'Second Half'),
        ('full_day', 'Full Day'),
    ]
    doctor = models.ForeignKey('InnerMember', on_delete=models.CASCADE)
    date = models.DateField()
    leave_type = models.CharField(max_length=20, choices=LEAVE_CHOICES)
    reason = models.TextField(blank=True, null=True)

    class Meta:
        unique_together = ('doctor', 'date')

    def __str__(self):
        return f"{self.doctor.user.first_name} - {self.date} ({self.get_leave_type_display()})"

    def covers_time_slot(self, time_slot, *, clinic=None):
        from clinic.models import ClinicSettings
        clinic = clinic or ClinicSettings.get()
        if self.leave_type == 'full_day':
            return True
        if self.leave_type == 'first_half' and clinic.lunch_start and time_slot < clinic.lunch_start:
            return True
        if self.leave_type == 'second_half' and clinic.lunch_start and time_slot >= clinic.lunch_start:
            return True
        return False

    def get_error_message(self):
        if self.leave_type == 'full_day':
            return "Doctor is on leave on this date."
        return "Doctor is on leave during this time."
    

# When an InnerMember is deleted we usually want to remove the related auth `User` as
# well (so there are no leftover accounts). Add a post_delete signal that deletes
# the `User` only if it still exists — this avoids trying to delete the `User` when
# the deletion originated from the `User` itself (which would already have removed
# the InnerMember via cascade).
from django.db.models.signals import post_delete
from django.dispatch import receiver


@receiver(post_delete, sender=InnerMember)
def _delete_user_with_inner_member(sender, instance, **kwargs):
    """Delete the related User when an InnerMember is removed.

    Uses a queryset delete after checking existence to avoid errors when the
    User has already been removed as part of a parent cascade.
    """
    user_id = getattr(instance, 'user_id', None)
    if not user_id:
        return
    from django.contrib.auth import get_user_model
    UserModel = get_user_model()
    try:
        qs = UserModel.objects.filter(pk=user_id)
        if qs.exists():
            qs.delete()
    except Exception:
        # Be defensive: do not let signal failures break the deletion flow.
        pass


class CaseFilePage(models.Model):
    SIDE_FRONT = 'front'
    SIDE_BACK = 'back'
    SIDE_CHOICES = [
        (SIDE_FRONT, 'Front'),
        (SIDE_BACK, 'Back'),
    ]

    patient = models.ForeignKey(
        'accounts.Patient', null=True, blank=True,
        on_delete=models.CASCADE,
        related_name='case_file_pages',
    )
    family_member = models.ForeignKey(
        'accounts.FamilyMember', null=True, blank=True,
        on_delete=models.CASCADE,
        related_name='case_file_pages',
    )
    page_number = models.PositiveIntegerField()
    sheet_number = models.PositiveIntegerField(default=1)
    side = models.CharField(max_length=5, choices=SIDE_CHOICES, default=SIDE_FRONT)
    is_legacy = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_case_file_pages',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_printed_at = models.DateTimeField(null=True, blank=True)
    printed_until_mm = models.FloatField(null=True, blank=True)
    letterhead_printed = models.BooleanField(default=False)

    class Meta:
        unique_together = [('patient', 'page_number'), ('family_member', 'page_number')]
        constraints = [models.CheckConstraint(
            condition=models.Q(patient__isnull=False, family_member__isnull=True)
            | models.Q(patient__isnull=True, family_member__isnull=False),
            name='case_file_one_person',
        )]
        ordering = ['page_number']

    @property
    def side_label(self):
        if self.is_legacy:
            return f"Page {self.page_number}"
        return f"Sheet {self.sheet_number} · {'Back' if self.side == self.SIDE_BACK else 'Front'}"

    def __str__(self):
        return f"Case File {self.patient_id} - Page {self.page_number}"


class CaseFileEntry(models.Model):
    page = models.ForeignKey(
        CaseFilePage,
        on_delete=models.CASCADE,
        related_name='entries',
    )
    visit = models.OneToOneField(
        'appointment.Visit',
        on_delete=models.CASCADE,
        related_name='case_file_entry',
    )
    added_at = models.DateTimeField(auto_now_add=True)
    printed_at = models.DateTimeField(null=True, blank=True)
    printed_top_mm = models.FloatField(null=True, blank=True)
    printed_bottom_mm = models.FloatField(null=True, blank=True)
    measured_height_mm = models.FloatField(null=True, blank=True)
    position = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = [
            'visit__appointment__appointment_date',
            'visit__appointment__time_slot',
            'visit__id',
        ]

    def __str__(self):
        return f"Page {self.page.page_number} - Visit {self.visit_id}"


class HelpTopic(models.Model):
    ROLE_ALL = 'all'
    ROLE_DOCTOR = 'doctor'
    ROLE_FRONTDESK = 'frontdesk'
    ROLE_BILLER = 'biller'
    ROLE_CHOICES = (
        (ROLE_ALL, 'All Staff'),
        (ROLE_DOCTOR, 'Doctor'),
        (ROLE_FRONTDESK, 'Front Desk'),
        (ROLE_BILLER, 'Biller'),
    )

    AREA_CHOICES = (
        ('daily_work', 'Daily work'),
        ('patients', 'Patients'),
        ('prescription', 'Prescription'),
        ('case_file', 'Case File'),
        ('billing', 'Billing'),
        ('medicine', 'Medicine'),
        ('therapy', 'Therapy'),
        ('settings', 'Settings'),
    )

    key = models.SlugField(
        max_length=80,
        unique=True,
        help_text='Unique identifier, e.g. "prescription", "case_file", "billing".',
    )
    title = models.CharField(max_length=160)
    area = models.CharField(max_length=40, choices=AREA_CHOICES, default='daily_work')
    page_url_names = models.JSONField(
        default=list,
        blank=True,
        help_text='List of Django URL names where this topic appears in the ? help drawer (e.g. ["doctor:dashboard", "case_files:builder"]).',
    )
    roles = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_ALL)
    summary = models.CharField(max_length=280, blank=True, help_text='1–2 line summary shown in cards and lists.')
    body = models.TextField(
        help_text='Simple Markdown: headings (##), numbered steps (1. ...), bullets (- ...), **bold**, `code`, :::tip ... :::, :::warning ... :::.',
    )
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['order', 'title']

    def __str__(self):
        return f"{self.title} ({self.key})"

    def render_body(self) -> str:
        from .help_markdown import render_help_markdown
        return render_help_markdown(self.body)

    @classmethod
    def allowed_role_values(cls, user):
        if not user or not user.is_authenticated:
            return []
        if user.is_superuser and not hasattr(user, 'innermember'):
            return [cls.ROLE_ALL, cls.ROLE_DOCTOR, cls.ROLE_FRONTDESK, cls.ROLE_BILLER]
        member = InnerMember.objects.filter(user=user).first()
        if not member:
            return [cls.ROLE_ALL] if user.is_superuser else []
        if member.role == 'doctor':
            return [cls.ROLE_ALL, cls.ROLE_DOCTOR]
        if member.role == 'biller':
            return [cls.ROLE_ALL, cls.ROLE_BILLER, cls.ROLE_FRONTDESK]
        return [cls.ROLE_ALL, member.role]

    @classmethod
    def for_user(cls, user):
        allowed = cls.allowed_role_values(user)
        if not allowed:
            return cls.objects.none()
        return cls.objects.filter(is_active=True, roles__in=allowed)

    def matches_url(self, *names: str) -> bool:
        targets = {n.strip() for n in names if n and n.strip()}
        if not targets:
            return False
        configured = {str(item).strip() for item in (self.page_url_names or []) if str(item).strip()}
        return bool(targets & configured)


class HelpTopicTranslation(models.Model):
    LANG_CHOICES = (('hi', 'Hindi'), ('gu', 'Gujarati'), ('en', 'English'))
    topic = models.ForeignKey(HelpTopic, on_delete=models.CASCADE, related_name='translations')
    lang = models.CharField(max_length=8, choices=LANG_CHOICES)
    title = models.CharField(max_length=160)
    summary = models.CharField(max_length=280, blank=True)
    body = models.TextField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=('topic', 'lang'), name='unique_help_topic_translation')]

    def __str__(self):
        return f'{self.topic.key} ({self.lang})'




