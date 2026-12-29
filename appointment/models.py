from datetime import datetime, timedelta

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone
from decimal import Decimal
from medicine import doses
from doctor.models import InnerMember
from accounts.models import *
from django.contrib.auth.models import User
from accounts.models import Patient, FamilyMember
from .file_validation import clean_original_filename, validate_uploaded_document
from .upload_paths import (
    lab_document_upload_path,
    patient_old_document_upload_path,
    patient_uploaded_document_upload_path,
)


def parse_dosage(dosage):
    """Return the four dose counts and meal timing from a stored dosage string."""
    try:
        parts = (dosage or '').split(' (', 1)
        dose_parts = [doses.amount(part) for part in parts[0].split('-')]
        meal = parts[1].replace(')', '') if len(parts) > 1 else 'after_food'
    except (TypeError, ValueError):
        dose_parts = []
        meal = 'after_food'

    morning = dose_parts[0] if len(dose_parts) > 0 else 0
    afternoon = dose_parts[1] if len(dose_parts) > 1 else 0
    evening = dose_parts[2] if len(dose_parts) > 3 else 0
    night_index = 3 if len(dose_parts) > 3 else 2
    night = dose_parts[night_index] if len(dose_parts) > night_index else 0
    return morning, afternoon, evening, night, meal

class Appointment(models.Model):
    BOOKED_STATUSES = ('pending', 'confirmed', 'completed')

    status_choices = [
        ('pending', 'Pending'),
        ('confirmed', 'Confirmed'),
        ('cancelled', 'Cancelled'),
        ('completed', 'Completed'),
        ('missed', 'Missed'),
    ]

    patient = models.ForeignKey(Patient, on_delete=models.CASCADE)

    family_member = models.ForeignKey(FamilyMember,on_delete=models.CASCADE,null=True,blank=True)

    doctor = models.ForeignKey(InnerMember,on_delete=models.CASCADE,null=True)

    booked_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name='booked_appointments')

    created_at = models.DateTimeField(auto_now_add=True, null=True)
    appointment_date = models.DateField()
    time_slot = models.TimeField()
    # Consultation type: in-person / phone / video
    CONSULTATION_CHOICES = [
        ('in_person', 'In Person'),
        ('phone', 'Phone'),
        ('video', 'Video'),
    ]
    
    consultation_type = models.CharField(
        max_length=20,
        choices=CONSULTATION_CHOICES,
        default='in_person'
    )
    
    is_archived = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True,blank=True)
    status = models.CharField(
        max_length=20,
        choices=status_choices,
        default='pending'
    )

    notes = models.TextField(blank=True, null=True)
    cancellation_reason = models.TextField(blank=True, null=True)

    late_entry = models.BooleanField(default=False)
    late_entry_reason = models.TextField(blank=True, null=True)
    late_entry_by = models.ForeignKey(InnerMember, on_delete=models.SET_NULL, null=True, blank=True, related_name='late_entries')
    late_entry_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['appointment_date', 'time_slot'], name='appt_date_time_idx'),
            models.Index(fields=['appointment_date', 'status'], name='appt_date_status_idx'),
            models.Index(fields=['status'], name='appt_status_idx'),
            models.Index(fields=['doctor', 'appointment_date'], name='appt_doctor_date_idx'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['doctor', 'appointment_date', 'time_slot'],
                condition=models.Q(
                    is_archived=False,
                    status__in=['pending', 'confirmed', 'completed'],
                ),
                name='unique_active_appointment_slot',
            ),
        ]

    @classmethod
    def visible_to_staff(cls, member):
        appointments = cls.objects.filter(is_archived=False)
        if member.role == 'doctor':
            return appointments.filter(models.Q(doctor=member) | models.Q(doctor=None))
        return appointments if member.role == 'biller' else appointments.none()

    def save(self, *args, request_outcome=None, **kwargs):
        fields = kwargs.get('update_fields')
        if self._state.adding or (fields is not None and 'status' not in fields) or self.status == 'pending':
            return super().save(*args, **kwargs)
        # Only the first decision handles the request. Later visits must not overwrite it.
        with transaction.atomic():
            super().save(*args, **kwargs)
            self.notifications.filter(kind='appointment_request', resolved_at=None).update(
                resolved_at=timezone.now(),
                outcome=request_outcome or f'{self.get_status_display()} by Clinic',
            )

    @property
    def patient_cancel_action(self):
        """Shared policy for the patient buttons and the locked POST check."""
        if self.is_archived or self.status not in ('pending', 'confirmed'):
            return None
        start = timezone.make_aware(
            datetime.combine(self.appointment_date, self.time_slot),
            timezone.get_default_timezone(),
        )
        remaining = start - timezone.now()
        if remaining <= timedelta(0):
            return None
        if remaining < timedelta(hours=settings.PATIENT_CANCEL_CUTOFF_HOURS):
            return 'call'
        return 'cancel'

    @property
    def is_overdue(self):
        import datetime
        return self.appointment_date < datetime.date.today() and self.status in ('pending', 'confirmed')

    @property
    def cancellation_event(self):
        # A request can be handled before its email is sent on transaction commit.
        for event in self.emails.all():
            if event.kind == 'appointment_rejected':
                return 'Rejected', 'Clinic', event.created_at
            if event.kind in ('appointment_cancelled', 'patient_cancelled_alert'):
                who = 'Patient' if event.kind == 'patient_cancelled_alert' else 'Clinic'
                return 'Cancelled', who, event.created_at
        notice = self.notifications.filter(kind='appointment_request', resolved_at__isnull=False).first()
        if notice and notice.outcome in ('Rejected by Clinic', 'Cancelled by Clinic', 'Cancelled by Patient'):
            label, who = notice.outcome.split(' by ')
            return label, who, notice.resolved_at
        return 'Cancelled', '', None

    @property
    def staff_status(self):
        if self.status == 'cancelled':
            return self.cancellation_event[0]
        if self.status == 'confirmed' and self.rx_state == 'in_progress':
            return 'In Visit'
        return self.get_status_display()

    @property
    def rx_state(self):
        if self.status in ('cancelled', 'missed'):
            return None
        visit = self.rx_visit
        if visit is None:
            return 'pending'
        if visit.visted_status == 'completed' and self.status == 'completed':
            return 'done'
        return 'in_progress'

    @property
    def rx_visit(self):
        prefetched_visits = getattr(self, '_prefetched_objects_cache', {}).get('visit_set')
        if prefetched_visits is not None:
            return max(prefetched_visits, key=lambda visit: visit.pk, default=None)
        return Visit.objects.filter(appointment_id=self.pk).order_by('-pk').first()

    def __str__(self):
        return f"{self.patient.user.username} - {self.appointment_date}"

    @classmethod
    def booked_slots(cls):
        return cls.objects.filter(status__in=cls.BOOKED_STATUSES, is_archived=False)

# Visit Model 
class Visit(models.Model):
    weight_kg = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    next_visit_date = models.DateField(null=True, blank=True)
    patient = models.ForeignKey(Patient,on_delete=models.CASCADE)
    doctor = models.ForeignKey(InnerMember,on_delete=models.CASCADE,null=True)
    appointment = models.ForeignKey(Appointment,on_delete=models.CASCADE,null=True)

    visted_status = models.CharField(max_length=20, default='in_progress')
    notes = models.TextField(blank=True, null=True)
    symptoms = models.TextField(blank=True, null=True)
    diagnosis = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.patient.user.username} - {self.doctor.user.username} on {self.appointment.appointment_date}"



# Prescription Model 
class Prescription(models.Model):
    visit = models.OneToOneField(Visit, on_delete=models.CASCADE)
    is_stock_deducted = models.BooleanField(default=False)
    pathya = models.TextField(blank=True, default='')
    apathya = models.TextField(blank=True, default='')
    vihar = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def pathya_list(self):
        return [line.strip() for line in self.pathya.splitlines() if line.strip()]

    @property
    def apathya_list(self):
        return [line.strip() for line in self.apathya.splitlines() if line.strip()]

    def __str__(self):
        return f"Prescription for {self.visit.patient.user.username} on {self.visit.appointment.appointment_date}"


class LabDocument(models.Model):
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name='lab_documents')
    file = models.FileField(upload_to=lab_document_upload_path)
    original_name = models.CharField(max_length=255)
    uploaded_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_lab_documents'
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-uploaded_at']

    def clean(self):
        super().clean()
        if self.file:
            self.original_name = clean_original_filename(self.original_name or self.file.name)
            validate_uploaded_document(self.file)

    def __str__(self):
        return f"{self.original_name} - {self.visit.patient.user.username}"


class PatientUploadedDocument(models.Model):
    class Type(models.TextChoices):
        LAB = 'lab', 'Lab report'
        PRESCRIPTION = 'prescription', 'Old prescription'
        OTHER = 'other', 'Other'

    document_type = models.CharField(max_length=16, choices=Type.choices, default=Type.OTHER)
    patient = models.ForeignKey(Patient,on_delete=models.CASCADE,related_name='uploaded_documents')
    family_member = models.ForeignKey(FamilyMember,on_delete=models.SET_NULL,null=True,blank=True,related_name='uploaded_documents')
    file = models.FileField(upload_to=patient_uploaded_document_upload_path)
    original_name = models.CharField(max_length=255)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL,null=True,blank=True,related_name='patient_uploaded_documents')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-uploaded_at']

    def clean(self):
        super().clean()
        if self.file:
            self.original_name = clean_original_filename(self.original_name or self.file.name)
            validate_uploaded_document(self.file)

    def __str__(self):
        owner = self.family_member.name if self.family_member else (self.patient.user.get_full_name() or self.patient.user.username)
        return f"{self.original_name} - {owner}"

# Prescription list 
class PrescriptionSequence(models.Model):
    """High-water mark retained when any visit or prescription is removed."""
    patient = models.OneToOneField(Patient, null=True, on_delete=models.CASCADE)
    family_member = models.OneToOneField(FamilyMember, null=True, on_delete=models.CASCADE)
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=(models.Q(patient__isnull=True, family_member__isnull=False)
                       | models.Q(patient__isnull=False, family_member__isnull=True)),
            name='prescription_sequence_one_owner',
        )]

    @classmethod
    def allocate(cls, visit):
        member_id = visit.appointment.family_member_id if visit.appointment_id else None
        owner = {'family_member_id': member_id} if member_id else {'patient_id': visit.patient_id}
        counter, _ = cls.objects.select_for_update().get_or_create(**owner)
        counter.last_number += 1
        counter.save(update_fields=['last_number'])
        return counter.last_number


class PrescriptionItemQuerySet(models.QuerySet):
    @transaction.atomic
    def bulk_create(self, objs, *args, **kwargs):
        items = list(objs)
        for item in items:
            item.assign_serial()
        return super().bulk_create(items, *args, **kwargs)


class PrescriptionItem(models.Model):
    objects = PrescriptionItemQuerySet.as_manager()

    class Meta:
        ordering = [models.Case(models.When(continued_date__isnull=False, then=0), default=1), 'sr_no']
        constraints = [
            models.UniqueConstraint(fields=['prescription', 'sr_no'], name='unique_serial_in_prescription'),
            models.CheckConstraint(condition=models.Q(sr_no__gt=0), name='positive_prescription_serial'),
        ]

    sr_no = models.PositiveIntegerField(editable=False, default=0)
    continued_from = models.ForeignKey('self', null=True, editable=False, on_delete=models.SET_NULL,
                                       related_name='continuations')
    continued_date = models.DateField(null=True, editable=False)
    continued_dose = models.JSONField(null=True, editable=False)
    medicine_label = models.CharField(max_length=255, blank=True, editable=False)
    position = models.PositiveIntegerField(default=0)

    @property
    def display_name(self):
        if self.medicine_variant_id:
            return self.medicine_variant.medicine.name
        return self.mix.public_name if hasattr(self, 'mix') else self.medicine_label

    SEVAN_KAAL_CHOICES = [
        ('before_food', 'Before Food'),
        ('after_food', 'After Food'),
        ('empty_stomach', 'Empty Stomach'),
        ('with_food', 'With Food'),
        ('between_meals', 'Between Meals'),
        ('bedtime', 'Bedtime'),
    ]

    prescription = models.ForeignKey(Prescription, on_delete=models.CASCADE, related_name="items")

    medicine_variant = models.ForeignKey('medicine.MedicineVariant', on_delete=models.SET_NULL, null=True, blank=True)
    dosage = models.CharField(max_length=100)
    dose_unit = models.CharField(max_length=8, choices=doses.UNIT_CHOICES, blank=True)
    quantity = models.PositiveIntegerField(null=True, blank=True)
    quantity_override = models.BooleanField(default=False)
    # Preserve the dispensing basis when the catalogue changes later.
    pack_size = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    pack_unit = models.CharField(max_length=8, choices=doses.PACK_CHOICES, blank=True)
    sevan_kaal = models.CharField(max_length=20, choices=SEVAN_KAAL_CHOICES, blank=True, default='')
    anupana = models.CharField(max_length=100, blank=True, default='')
    days = models.IntegerField()
    notes = models.TextField(blank=True, null=True)
    should_deduct    = models.BooleanField(default=True) 
    was_deducted = models.BooleanField(default=False)
    
    # Billing tracking - tracks which bill this item was included in
    billed_on = models.DateTimeField(null=True, blank=True)  # when the bill was generated
    bill_id = models.IntegerField(null=True, blank=True)  # which bill ID
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def dose_parts(self):
        return tuple(Decimal(n) for n in parse_dosage(self.dosage)[:4])

    @property
    def dose_display(self):
        return doses.dose_label(self.dose_parts, self.dose_unit)

    @property
    def dose_title(self):
        return doses.dose_title(self.dose_parts, self.dose_unit)

    @property
    def quantity_display(self):
        if not self.medicine_variant_id and hasattr(self, "mix"):
            return self.mix.weight
        if self.quantity is None:
            return '—'
        variant = self.medicine_variant
        pack_name = variant.pack_name if variant else 'pack'
        pack_plural = variant.pack_plural if variant else 'packs'
        shown = f'{self.quantity} {pack_name if self.quantity == 1 else pack_plural}'
        required = self.quantity_required
        if self.quantity_override and required and self.quantity < required:
            return f'{shown} · needs {required}'
        return shown

    @property
    def quantity_required(self):
        if not self.medicine_variant_id or not self.pack_size or not self.pack_unit:
            return None
        return doses.pack_quantity(
            self.dose_parts, self.days, self.dose_unit, self.pack_size, self.pack_unit
        )

    @property
    def quantity_underfilled(self):
        required = self.quantity_required
        return bool(self.quantity_override and required and self.quantity < required)

    @property
    def dose_locked(self):
        return self.was_deducted or bool(self.billed_on and self.quantity)

    def set_quantity(self, unit='', override=None, *, require_quantity=True):
        variant = self.medicine_variant
        kind = variant.medicine.medicine_type
        self.dose_unit = unit or (kind.default_unit if kind else '')
        allowed = kind.allowed_units if kind and kind.allowed_units else doses.UNITS
        if self.dose_unit not in allowed and (self.dose_unit or require_quantity):
            raise ValueError('Choose an allowed dose unit.')
        self.pack_size, self.pack_unit = variant.pack_size, variant.pack_unit
        self.quantity_override = override not in (None, '')
        if self.quantity_override:
            if not str(override).isdigit():
                raise ValueError('Enter a whole pack quantity.')
            self.quantity = int(override)
        else:
            self.quantity = doses.pack_quantity(
                self.dose_parts, self.days, self.dose_unit, self.pack_size, self.pack_unit,
            )
        if self.quantity is None and not require_quantity:
            return
        if not self.quantity or self.quantity > 2147483647:
            raise ValueError('Enter a positive whole quantity in packs.')

    @property
    def can_edit_dose(self):
        return not self.dose_locked and (self.medicine_variant_id is not None or hasattr(self, 'mix'))

    @property
    def dose_snapshot(self):
        data = {
            'slots': [doses.number(value) for value in self.dose_parts], 'unit': self.dose_unit,
            'meal': self.sevan_kaal or parse_dosage(self.dosage)[4], 'days': self.days,
            'anupana': self.anupana.strip(), 'notes': (self.notes or '').strip(),
            'variant': self.medicine_variant_id,
        }
        if not self.medicine_variant_id and hasattr(self, 'mix'):
            data['ingredients'] = sorted(
                [part.medicine_id, doses.number(part.quantity), part.unit]
                for part in self.mix.ingredients.all()
            )
        return data

    @property
    def dose_changed(self):
        return bool(self.continued_date and self.continued_dose != self.dose_snapshot)

    def assign_serial(self):
        visit = self.prescription.visit
        if self.continued_from_id:
            source = self.continued_from
            previous = source.prescription.visit
            if (visit.patient_id != previous.patient_id
                    or visit.appointment.family_member_id != previous.appointment.family_member_id
                    or (previous.appointment.appointment_date, previous.appointment.time_slot, previous.pk)
                    >= (visit.appointment.appointment_date, visit.appointment.time_slot, visit.pk)):
                raise ValueError('Choose an earlier item for this patient.')
            self.sr_no = source.sr_no
            self.continued_date = previous.appointment.appointment_date
            self.continued_dose = source.dose_snapshot
        else:
            self.sr_no = PrescriptionSequence.allocate(visit)
        if self.medicine_variant_id:
            self.medicine_label = self.medicine_variant.medicine.name

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self._state.adding or self.pk is None:
            self.assign_serial()
        # Direct creation without a submitted prescription can leave quantity pending.
        if self._state.adding and self.medicine_variant_id and self.quantity is None:
            self.set_quantity(self.dose_unit, require_quantity=False)
        elif self._state.adding and self.medicine_variant_id and not self.dose_unit:
            self.set_quantity(override=self.quantity, require_quantity=False)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Prescription Item for {self.prescription.visit.patient.user.username} on {self.prescription.visit.appointment.appointment_date}"

class PatientOldDocument(models.Model):
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name='old_documents')
    family_member = models.ForeignKey(FamilyMember, on_delete=models.SET_NULL, null=True, blank=True, related_name='old_documents')
    file = models.FileField(upload_to=patient_old_document_upload_path)
    original_name = models.CharField(max_length=255)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='uploaded_old_documents')
    uploaded_at = models.DateTimeField(auto_now_add=True)


    class Meta:
        ordering = ['-uploaded_at']

    def clean(self):
        super().clean()
        if self.file:
            self.original_name = clean_original_filename(self.original_name or self.file.name)
            validate_uploaded_document(self.file)

    def __str__(self):
        owner = self.family_member.name if self.family_member else (self.patient.user.get_full_name() or self.patient.user.username)
        return f"{self.original_name} - {owner} (Old Data)"


class PrescriptionMix(PrescriptionItem):
    prescriptionitem_ptr = models.OneToOneField(
        PrescriptionItem, on_delete=models.CASCADE, parent_link=True,
        primary_key=True, related_name='mix',
    )
    name = models.CharField(max_length=100)
    hide_on_print = models.BooleanField(default=False)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    price_override = models.BooleanField(default=False)

    @property
    def weight(self):
        totals = {}
        for part in self.ingredients.all():
            totals[part.unit] = totals.get(part.unit, 0) + part.quantity
        return ' + '.join(f'{doses.number(q)} {u}' for u, q in totals.items())

    @property
    def description(self):
        parts = ' + '.join(
            f'{p.medicine.medicine.name} {doses.number(p.quantity)} {p.unit}'
            for p in self.ingredients.all()
        )
        return f'{self.name} ({parts})'

    @property
    def public_name(self):
        return self.name if self.hide_on_print else self.description

    @property
    def editor_json(self):
        import json
        return json.dumps(dict(
            name=self.name, hidden=self.hide_on_print,
            price=str(self.price) if self.price_override else '',
            parts=[dict(id=p.medicine_id, quantity=doses.number(p.quantity))
                   for p in self.ingredients.all()],
        ))


class PrescriptionMixItem(models.Model):
    mix = models.ForeignKey(PrescriptionMix, on_delete=models.CASCADE, related_name='ingredients')
    medicine = models.ForeignKey('medicine.MedicineVariant', on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=12, decimal_places=6)
    unit = models.CharField(max_length=2, choices=[('g', 'g'), ('ml', 'ml')])
    pack_size = models.DecimalField(max_digits=12, decimal_places=6)

    class Meta:
        ordering = ['pk']
        unique_together = [('mix', 'medicine')]
