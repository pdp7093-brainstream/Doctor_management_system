from django.db import models, transaction
from django.utils import timezone
from datetime import date
from django.core.validators import MinValueValidator, RegexValidator
from decimal import Decimal
from .doses import UNIT_CHOICES as DOSE_CHOICES, PACK_CHOICES

class MedicineType(models.Model):
    default_unit = models.CharField(max_length=8, choices=DOSE_CHOICES, blank=True)
    allowed_units = models.JSONField(default=list, blank=True)
    quick_steps = models.CharField(max_length=100, blank=True)
    manual_quantity = models.BooleanField(default=False)
    name = models.CharField(max_length=50, unique=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name


class Medicine(models.Model):
    name = models.CharField(max_length=200)
    short_name = models.CharField(max_length=50, unique=True)
    medicine_type = models.ForeignKey(
        MedicineType,
        on_delete=models.PROTECT,
        related_name='medicines',
        null=True,
        blank=True
    )
    company = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @transaction.atomic
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.variants.exists():
            MedicineVariant.objects.create(medicine=self, power="", cost_price=0)

    def __str__(self):
        return f"{self.name} ({self.short_name})"

class MedicineVariant(models.Model):
    pack_size = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True,
                                    validators=[MinValueValidator(Decimal('0.000001'))])
    pack_unit = models.CharField(max_length=8, choices=PACK_CHOICES, blank=True)
    medicine = models.ForeignKey(
        Medicine,
        on_delete=models.CASCADE,
        related_name='variants'
    )

    power = models.CharField(max_length=50, blank=True)
    free_sample = models.BooleanField(default=False)

    cost_price = models.DecimalField(max_digits=8, decimal_places=2)
    selling_price = models.DecimalField(max_digits=8, decimal_places=2,default=0)

    # Pack balance is used by the store's existing stock filters.
    stock = models.DecimalField(max_digits=22, decimal_places=12, default=0,
                                validators=[MinValueValidator(0)])
    stock_qty_base = models.DecimalField(max_digits=26, decimal_places=10, default=0,
                                         editable=False, validators=[MinValueValidator(0)])

    UNIT_CHOICES = [
        ('piece', 'Piece'),
        ('tablet', 'Tablet'),
        ('bottle', 'Bottle'),
        ('strip', 'Strip'),
        ('jar', 'Jar'),
        ('box', 'Box'),
        ('packet', 'Packet'),
        ('tube', 'Tube'),
        ('sachet', 'Sachet'),
        ('ml', 'ML'),
        ('gm', 'Gram'),
    ]
    unit = models.CharField(max_length=10, choices=UNIT_CHOICES, default='piece')

    unit_per_strip = models.IntegerField(null=True, blank=True)

    low_stock_alert = models.PositiveIntegerField(default=10)
    low_stock_alert_sent_at = models.DateTimeField(null=True, blank=True, editable=False)

    mfg_date = models.DateField(null=True, blank=True)
    exp_date = models.DateField(null=True, blank=True)

    def save(self, *args, **kwargs):
        fields = kwargs.get('update_fields')
        if self._state.adding:
            self.stock_qty_base = Decimal(str(self.stock)) * Decimal(str(self.pack_size or 1))
            return super().save(*args, **kwargs)
        if fields is not None and not {'stock', 'stock_qty_base', 'pack_size'}.intersection(fields):
            return super().save(*args, **kwargs)

        from notifications.emails import low_stock
        from notifications.services import stock_changed

        # Keep the alert marker in sync even if a stale variant is saved.
        with transaction.atomic():
            previous = type(self).objects.select_for_update().get(pk=self.pk)
            self.low_stock_alert_sent_at = previous.low_stock_alert_sent_at
            level = (previous.low_stock_alert if fields is not None and 'low_stock_alert' not in fields
                     else int(self.low_stock_alert))
            size = Decimal(str(self.pack_size or 1))
            stock = Decimal(str(self.stock))
            if fields and 'stock_qty_base' in fields:
                stock = (self.stock_qty_base / size).quantize(Decimal('1e-12'))
            elif size != (previous.pack_size or 1) or stock == 0:
                self.stock_qty_base = stock * size
            elif stock != previous.stock:
                # Keep the exact remainder when adding packs to a repeating fraction.
                delta = stock - previous.stock
                if delta == int(delta):
                    self.stock_qty_base = previous.stock_qty_base + delta * size
                else:
                    self.stock_qty_base = stock * size
            else:
                self.stock_qty_base = previous.stock_qty_base
            self.stock = stock
            if fields is not None:
                fields = set(fields) | {'stock', 'stock_qty_base'}
                kwargs['update_fields'] = fields
            notify = stock < previous.stock and stock <= level and not self.low_stock_alert_sent_at
            if stock > level:
                self.low_stock_alert_sent_at = None
            elif notify:
                self.low_stock_alert_sent_at = timezone.now()
            if fields is not None:
                kwargs['update_fields'] = set(fields) | {'low_stock_alert_sent_at'}
            super().save(*args, **kwargs)
            if stock != previous.stock or level != previous.low_stock_alert:
                stock_changed(self, restored=stock > level)
            if notify:
                low_stock(self, self.low_stock_alert_sent_at)

    def __str__(self):
        return f"{self.medicine.short_name} - {self.power}"

    @property
    def is_low_stock(self):
        return self.stock <= self.low_stock_alert

    @property
    def is_expired(self):
        return self.exp_date and self.exp_date < date.today()

    # ------------------------------------------------------------------
    # Strip / unit computed properties (no extra DB fields)
    # ------------------------------------------------------------------

    PACK_NAMES = ("bottle", "strip", "box", "jar", "tube", "packet")

    @property
    def pack_name(self):
        return self.unit if self.unit in self.PACK_NAMES else "pack"

    @property
    def pack_plural(self):
        return "boxes" if self.pack_name == "box" else self.pack_name + "s"

    @property
    def stock_packs(self):
        return f"{Decimal(self.stock).normalize():f}"

    @property
    def stock_label(self):
        name = self.pack_name if self.stock == 1 else self.pack_plural
        size = f" ({self.pack_label} each)" if self.pack_size and self.pack_unit else ""
        if self.stock != int(self.stock) and self.pack_size and self.pack_unit:
            packs = f"{self.stock:,.12f}".rstrip("0").rstrip(".")
            return f"{packs} {name} ({self.stock_qty_base.normalize():f} {self.pack_unit})"
        return f"{int(self.stock):,} {name}{size}"

    @property
    def pack_label(self):
        if not self.pack_size or not self.pack_unit:
            return "—"
        return f"{Decimal(self.pack_size).normalize():f} {self.pack_unit}"

    @property
    def stock_breakdown(self):
        """
        Dynamically calculate strips and remaining loose units from stock.

        Returns:
            dict: {"strips": int, "remaining_units": int}
                  If unit_per_strip is 0 or None the entire stock is treated
                  as loose units (strips = 0) to avoid ZeroDivisionError.
        """
        ups = self.unit_per_strip  # units per strip
        if not ups:  # handles None and 0
            return {"strips": 0, "remaining_units": self.stock}
        return {
            "strips": self.stock // ups,
            "remaining_units": self.stock % ups,
        }

    @property
    def stock_display(self):
        """
        Human-readable stock string, e.g.  '10 strips'  or  '9 strips 5 tablets'.

        Returns:
            str: formatted stock string
        """
        breakdown = self.stock_breakdown
        strips = breakdown["strips"]
        remaining = breakdown["remaining_units"]
        unit_label = self.get_unit_display().lower()  # 'piece', 'ml', 'gram' …

        if strips and remaining:
            return f"{strips} strip{'s' if strips != 1 else ''} {remaining} {unit_label}{'s' if remaining != 1 else ''}"
        if strips:
            return f"{strips} strip{'s' if strips != 1 else ''}"
        return f"{remaining} {unit_label}{'s' if remaining != 1 else ''}"

    def strips_to_units(self, strips: int) -> int:
        """
        Convert a number of strips into individual units.

        Usage example:
            variant.strips_to_units(5)  →  50  (if unit_per_strip = 10)

        Args:
            strips (int): number of strips to convert

        Returns:
            int: total units; 0 when unit_per_strip is not set
        """
        ups = self.unit_per_strip or 0
        return strips * ups
    
class Vendor(models.Model):
    name = models.CharField(max_length=255)
    phone = models.CharField(max_length=10,blank=True,null=True)
    email = models.EmailField(blank=True,null=True)
    address = models.TextField(blank=True, null=True)
    gstin = models.CharField(
        "GSTIN", max_length=15, blank=True, null=True, unique=True,
        validators=[RegexValidator(
            r"\A[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\Z",
            "Enter a valid GSTIN, e.g. 24ABCDE1234F1Z5.",
        )],
    )
    drug_license_no = models.TextField("Drug License No.", blank=True)

    def normalize_gstin(self):
        self.gstin = (self.gstin or "").strip().upper() or None

    def clean_fields(self, exclude=None):
        self.normalize_gstin()
        super().clean_fields(exclude=exclude)

    def save(self, *args, **kwargs):
        self.normalize_gstin()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name
    

class Purchase(models.Model):
    vendor = models.ForeignKey(Vendor, on_delete=models.CASCADE, null=True, blank=True)
    date = models.DateField(default=timezone.localdate)
    invoice_no = models.CharField(max_length=100, blank=True)
    bill = models.FileField(upload_to='purchase_bills/%Y/%m/', blank=True)
    total_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)

    status_choices = [
    ('draft', 'Draft'),
    ('ordered', 'Ordered'),
    ('received', 'Received'),
    ]

    status = models.CharField(max_length=20, choices=status_choices, default='ordered',null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True,null=True, blank=True)


class PurchaseItem(models.Model):
    purchase = models.ForeignKey(Purchase, on_delete = models.CASCADE,related_name = "items")
    medicine_variant = models.ForeignKey(MedicineVariant, on_delete = models.CASCADE)

    batch_no = models.CharField(max_length=100, blank=True, default='')
    expiry_date = models.DateField(null=True, blank=True)
    bought_unit = models.CharField(max_length=5, blank=True)  # Blank on legacy receipts
    quantity_strips = models.DecimalField(max_digits=14, decimal_places=4)
    mfg_date = models.DateField(null=True, blank=True)
    selling_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    unit_per_strip = models.IntegerField()

    #Price 
    strip_price = models.DecimalField(max_digits =10, decimal_places = 2, default = 0)
    tax_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    #Calculated prices (saved so you don't have to compute them at query time)

    total_units = models.DecimalField(max_digits=26, decimal_places=10, default=0)
    final_amount = models.DecimalField(max_digits = 12,decimal_places = 2, default =0)
    effective_unit_cost = models.DecimalField(max_digits=10,decimal_places = 2,default=0)

    @property
    def price_unit(self):
        return {'g': 'kg', 'ml': 'L'}.get(self.bought_unit, self.bought_unit or 'pack')

    @property
    def quantity_label(self):
        unit = self.bought_unit or 'pack'
        if unit == 'pack' and self.quantity_strips != 1:
            unit = 'packs'
        return f"{Decimal(self.quantity_strips).normalize():f} {unit}"
