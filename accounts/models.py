from django.db import models, transaction
from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver
from appointment.upload_paths import patient_profile_picture_upload_path

class CaseNumberMixin:
    def save(self, *args, **kwargs):
        if isinstance(self, Patient) and self.case_no:
            with transaction.atomic():
                CaseNumberSequence.objects.select_for_update().get(pk=1)
                if FamilyMember.objects.filter(case_no__iexact=self.case_no).exists():
                    raise ValueError("Case number already assigned to a family member.")
                return super().save(*args, **kwargs)
        if isinstance(self, FamilyMember) and not self._state.adding:
            self.case_no = type(self).objects.values_list('case_no', flat=True).get(pk=self.pk)
            return super().save(*args, **kwargs)

        with transaction.atomic():
            sequence = CaseNumberSequence.objects.select_for_update().get(pk=1)
            while True:
                sequence.last_number += 1
                number = f"{sequence.prefix}{sequence.last_number:0{sequence.number_width}d}"
                if not any(model.objects.filter(case_no__iexact=number).exists()
                           for model in (Patient, FamilyMember)):
                    break
            sequence.save(update_fields=['last_number'])
            self.case_no = number
            return super().save(*args, **kwargs)


class Patient(CaseNumberMixin, models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    phone = models.CharField(max_length=15, unique=True, db_index=True, blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    dob = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=20, null=True, blank=True)
    bld_grop = models.CharField(max_length=10, null=True, blank=True)
    
    profile_picture = models.ImageField(
        upload_to=patient_profile_picture_upload_path,
        null=True, 
        blank=True, 
        default='profile_pictures/default-avatar.png'
    )
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)
    invite_sent_at = models.DateTimeField(null=True, blank=True)
    case_no = models.CharField("Case No.", max_length=50, blank=True, default="", db_index=True)

    @property
    def login_status(self):
        if self.user.has_usable_password() and self.user.email:
            return 'active'
        if self.user.email and self.invite_sent_at:
            return 'invited'
        return 'none'

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.email} - {self.phone}"

    class Meta:
        db_table = 'accounts_patient'
        verbose_name = 'Patient'
        verbose_name_plural = 'Patients'
        constraints = [models.UniqueConstraint(fields=['case_no'], name='accounts_patient_case_no_uniq')]


class CaseNumberSequence(models.Model):
    last_number = models.PositiveBigIntegerField(default=0)
    number_width = models.PositiveSmallIntegerField(default=1)
    prefix = models.CharField(max_length=50, blank=True, default='')

    class Meta:
        db_table = 'accounts_casenumbersequence'


class FamilyMember(CaseNumberMixin, models.Model):
    GENDER_CHOICES = [
        ('male', 'Male'),('female', 'Female'),('other', 'Other'),
    ]
    BLOOD_GROUP_CHOICES = [
        ('A+', 'A+'), ('A-', 'A-'),('B+', 'B+'), ('B-', 'B-'),
        ('O+', 'O+'), ('O-', 'O-'),('AB+', 'AB+'), ('AB-', 'AB-'),
    ]

    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="members")
    name = models.CharField(max_length=100)
    relation = models.CharField(max_length=50)
    phone = models.CharField(max_length=15, blank=True, null=True)
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, null=True, blank=True)
    dob = models.DateField(null=True, blank=True)
    bld_grop = models.CharField(max_length=10, choices=BLOOD_GROUP_CHOICES, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    case_no = models.CharField("Case No.", max_length=50, blank=True, default="", db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['case_no'], name='accounts_family_case_no_uniq')]
        unique_together = ('patient', 'name', 'relation')
        db_table = 'accounts_familymember'
        verbose_name = 'Family Member'
        verbose_name_plural = 'Family Members'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.relation}) - {self.patient.user.get_full_name() or self.patient.user.email}"
    
    def get_patient_name(self):
        """Helper method to get associated patient's name"""
        return self.patient.user.get_full_name() or self.patient.user.email


class PatientFeedback(models.Model):
    RATING_CHOICES = [(i, str(i)) for i in range(1, 6)]

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=100)
    email = models.EmailField(blank=True, default='')
    phone = models.CharField(max_length=15, blank=True, default='')
    rating = models.PositiveSmallIntegerField(choices=RATING_CHOICES, default=5)
    message = models.TextField()
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'accounts_patientfeedback'
        ordering = ['-created_at']
        verbose_name = 'Patient Feedback'
        verbose_name_plural = 'Patient Feedbacks'

    def __str__(self):
        return f"{self.name} — {'⭐' * self.rating} ({self.created_at:%d %b %Y})"
