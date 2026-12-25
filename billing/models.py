from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.validators import FileExtensionValidator, RegexValidator
from django.db import models
from clinic.models import ClinicSettings, GST_VALIDATORS
from appointment.models import Visit
from medicine.models import MedicineVariant


class BillSequence(models.Model):
    name = models.CharField(max_length=32, primary_key=True)
    last_number = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    @staticmethod
    def format_number(prefix, number):
        return f"{(prefix or '').strip() or 'BILL'}-{number:04d}"

    @classmethod
    def preview_number(cls, prefix):
        last = cls.objects.filter(name='bill_numbers').values_list('last_number', flat=True).first()
        return cls.format_number(prefix, (last or 0) + 1)

    @classmethod
    def next_bill_number(cls):
        from django.db import transaction

        with transaction.atomic():
            sequence, _ = cls.objects.select_for_update().get_or_create(
                name='bill_numbers',
                defaults={'last_number': 0},
            )
            sequence.last_number += 1
            sequence.save(update_fields=['last_number', 'updated_at'])
            return cls.format_number(ClinicSettings.get().bill_prefix, sequence.last_number)

    def __str__(self):
        return f'{self.name}: {self.last_number}'


def medicine_gst_default():
    return ClinicSettings.get().default_gst


def consultation_gst_default():
    return ClinicSettings.get().consultation_gst


def gst_for(amount, rate):
    return (Decimal(amount) * Decimal(rate) / 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class Bill(models.Model):

    PAYMENT_METHOD = [
        ('cash', 'Cash'),
        ('card', 'Card'),
        ('upi', 'UPI'),
        ('online', 'Online'),
    ]

    PAYMENT_STATUS = [
        ('unpaid', 'Unpaid'),
        ('paid', 'Paid'),
        ('partial', 'Partial'),
    ]

    visit          = models.ForeignKey(
        Visit, on_delete=models.CASCADE, related_name='bills'
    )
    bill_number    = models.CharField(max_length=20, unique=True)
    
    # Addon bill tracking
    is_addon = models.BooleanField(default=False)  # True = this is an addon/amendment bill
    parent_bill = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='addons'
    )  # Reference to the original bill
    
    bill_date      = models.DateField(auto_now_add=True)
    consultation_fee = models.DecimalField(max_digits=10,decimal_places=2,default=0)
    subtotal       = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    gst_percent    = models.DecimalField(max_digits=5, decimal_places=2, default=medicine_gst_default, validators=GST_VALIDATORS)
    consultation_gst_percent = models.DecimalField(max_digits=5, decimal_places=2, default=consultation_gst_default, validators=GST_VALIDATORS)
    gst_amount     = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    discount       = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total          = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    payment_method = models.CharField(
        max_length=10, choices=PAYMENT_METHOD, blank=True, default=''
    )
    payment_ref = models.CharField('UTR / Ref no.', max_length=100, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    collected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='payments_collected',
    )
    payment_status = models.CharField(
        max_length=10, choices=PAYMENT_STATUS, default='unpaid'
    )

    notes          = models.TextField(blank=True, null=True)
    is_archived    = models.BooleanField(default=False)
    archived_at    = models.DateTimeField(null=True, blank=True)
    created_at     = models.DateTimeField(auto_now_add=True)
    updated_at     = models.DateTimeField(auto_now=True)

    @property
    def gross_charges(self):
        return self.consultation_fee + self.subtotal

    @property
    def net_subtotal(self):
        return self.gross_charges - self.discount

    @property
    def consultation_gst_amount(self):
        return gst_for(self.consultation_fee, self.consultation_gst_percent)

    @property
    def medicine_gst_amount(self):
        return self.gst_amount - self.consultation_gst_amount

    @property
    def therapy_total(self):
        if not self.pk:
            return Decimal('0')
        return sum((item.amount for item in self.therapy_items.all()), Decimal('0'))

    @property
    def medicine_base(self):
        return self.subtotal - self.therapy_total

    def calculate_totals(self):
        self.gst_amount = gst_for(self.medicine_base, self.gst_percent) + self.consultation_gst_amount
        self.total = self.net_subtotal + self.gst_amount

    def save(self, *args, **kwargs):
        fields = kwargs.get('update_fields')
        if fields is None or set(fields) & {'consultation_fee', 'subtotal', 'gst_percent', 'consultation_gst_percent', 'discount'}:
            self.calculate_totals()
            if fields is not None:
                kwargs['update_fields'] = set(fields) | {'gst_amount', 'total'}

        # Bill number auto generate with a locked sequence row.
        if not self.bill_number:
            self.bill_number = BillSequence.next_bill_number()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.bill_number} - {self.visit.patient.user.get_full_name()}"


class BillItem(models.Model):
    bill             = models.ForeignKey(
        Bill, on_delete=models.CASCADE, related_name='items'
    )
    medicine_variant = models.ForeignKey(
        MedicineVariant, on_delete=models.SET_NULL,
        null=True, blank=True
    )
    medicine_name    = models.CharField(max_length=200)  # snapshot
    power            = models.CharField(max_length=50)   # snapshot
    quantity         = models.PositiveIntegerField(default=0)
    unit_price       = models.DecimalField(max_digits=8, decimal_places=2)
    total_price      = models.DecimalField(max_digits=10, decimal_places=2)

    def save(self, *args, **kwargs):
        self.total_price = self.quantity * self.unit_price
        super().save(*args, **kwargs)

    @property
    def pack_label(self):
        variant = self.medicine_variant
        if not variant or not variant.pack_size or not variant.pack_unit:
            return '—'
        return f'{variant.pack_size.normalize():f} {variant.pack_unit}'

    def __str__(self):
        return f"{self.medicine_name} x{self.quantity}"


class PaymentSettings(models.Model):
    upi_id = models.CharField('UPI ID', max_length=100, blank=True, validators=[
        RegexValidator(r'\A[A-Za-z0-9][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9.-]*[A-Za-z0-9]\Z',
                       'Enter a valid UPI ID, such as name@bank.')
    ])
    payee_name = models.CharField(max_length=100, blank=True)
    accept_cash = models.BooleanField(default=True)
    accept_upi = models.BooleanField('Accept UPI', default=True)
    qr_image = models.ImageField('Fallback QR image', upload_to='payments/', blank=True,
                                 validators=[FileExtensionValidator(['png', 'jpg', 'jpeg', 'webp'])])

    class Meta:
        verbose_name = verbose_name_plural = 'Payment settings'
        constraints = [models.CheckConstraint(condition=models.Q(pk=1), name='one_payment_settings_row')]

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.upi_id and not self.payee_name:
            raise ValidationError({'payee_name': 'Enter the payee name for this UPI ID.'})

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get(cls):
        return cls.objects.get_or_create(pk=1)[0]

    def methods(self):
        enabled = {'cash': self.accept_cash, 'upi': self.accept_upi}
        return [(key, label) for key, label in Bill.PAYMENT_METHOD if enabled.get(key, False)]

    def __str__(self):
        return 'Payment settings'
