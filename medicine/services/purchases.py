from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from medicine.models import MedicineVariant, PurchaseItem, Vendor


def receive_item(item, quantity, price, tax=Decimal('0'), discount=Decimal('0'),
                 mfg_date=None, expiry_date=None, *, loose_units=False):
    """Receive one purchase line within the caller's locked purchase transaction."""
    variant = MedicineVariant.objects.select_for_update().get(pk=item.medicine_variant_id)
    units = quantity * item.unit_per_strip
    subtotal = quantity * price
    amount = subtotal + subtotal * tax / 100 - discount
    item.strip_price = price
    item.tax_percent = tax
    item.discount_amount = discount
    item.total_units = units
    item.final_amount = amount
    item.effective_unit_cost = amount / units if units else Decimal('0')
    item.expiry_date = expiry_date or None
    item.save()

    variant.stock += units
    variant.cost_price = item.effective_unit_cost
    if not loose_units:
        variant.unit_per_strip = item.unit_per_strip
    if mfg_date:
        variant.mfg_date = mfg_date
    if expiry_date:
        variant.exp_date = expiry_date
    variant.save()
    return amount


def finish_receipt(purchase, total):
    purchase.total_amount = total
    purchase.status = 'received'
    purchase.save(update_fields=['total_amount', 'status'])


class BillForm(forms.Form):
    vendor = forms.ModelChoiceField(queryset=Vendor.objects.all())
    invoice_no = forms.CharField(max_length=100, required=False)
    invoice_date = forms.DateField(required=False)
    bill = forms.FileField(required=False)

    def clean_bill(self):
        upload = self.cleaned_data['bill']
        if upload:
            signatures = {'.pdf': b'%PDF-', '.jpg': b'\xff\xd8\xff', '.jpeg': b'\xff\xd8\xff',
                          '.png': b'\x89PNG\r\n\x1a\n'}
            signature = signatures.get(Path(upload.name).suffix.lower())
            header = upload.read(8)
            upload.seek(0)
            if not signature or not header.startswith(signature) or upload.size > 10 * 1024 * 1024:
                raise ValidationError('Upload a JPG, PNG or PDF up to 10 MB.')
        return upload


class LineForm(forms.Form):
    quantity_strips = forms.DecimalField(max_digits=14, decimal_places=4, min_value=Decimal('0.0001'))
    bought_unit = forms.CharField(required=False)
    strip_price = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0)
    tax_percent = forms.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100)
    selling_price = forms.DecimalField(max_digits=8, decimal_places=2, min_value=0, required=False)
    batch_no = forms.CharField(max_length=100, required=False)
    mfg_date = forms.DateField(required=False)
    expiry_date = forms.DateField(required=False)


def money(amount):
    return amount.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def make_line(variant, row, default_gst):
    if not row['quantity_strips']:
        raise ValidationError('Enter at least 1 pack for every selected medicine.')
    row['tax_percent'] = row['tax_percent'] or default_gst
    form = LineForm(row)
    if not form.is_valid():
        field = next(iter(form.errors))
        raise ValidationError(f'{form.fields[field].label or field.replace("_", " ").capitalize()} – {form.errors[field][0]}')
    line = PurchaseItem(medicine_variant=variant, unit_per_strip=1, **form.cleaned_data)
    if line.mfg_date and line.expiry_date and line.expiry_date <= line.mfg_date:
        raise ValidationError('Expiry must be after the manufacturing date.')
    line.bought_unit = line.bought_unit or 'pack'
    quantity = line.quantity_strips
    size = variant.pack_size or Decimal(1)
    if line.bought_unit == 'pack':
        if quantity != int(quantity):
            raise ValidationError('Enter a whole number of packs.')
        line.total_units = quantity * size
        subtotal = money(quantity * line.strip_price)
    else:
        units = {'g': ('kg', 'g'), 'ml': ('L', 'ml')}.get(variant.pack_unit, ())
        if not variant.pack_size or line.bought_unit not in units:
            raise ValidationError('Choose a loose unit that matches the medicine pack.')
        line.total_units = quantity * (1000 if line.bought_unit in ('kg', 'L') else 1)
        subtotal = money(line.total_units * line.strip_price / 1000)
    line.final_amount = subtotal + money(subtotal * line.tax_percent / 100)
    line.effective_unit_cost = money(line.final_amount * size / line.total_units)
    if line.effective_unit_cost >= 1000000 or line.final_amount >= 10000000000:
        raise ValidationError('Check the quantity and buying price.')
    return line


def lock_inventory(purchase, ids):
    old = list(purchase.items.all()) if purchase.pk and purchase.status == 'received' else []
    keys = set(ids).union(item.medicine_variant_id for item in old)
    variants = {v.pk: v for v in MedicineVariant.objects.select_for_update()
                .filter(pk__in=keys).order_by('pk')}
    changes = defaultdict(Decimal)
    for item in old:
        variant = variants[item.medicine_variant_id]
        # Older receipts recorded stock in packs, before base-unit purchases.
        changes[variant.pk] -= item.total_units * (1 if item.bought_unit else variant.pack_size or 1)
    return variants, changes


def apply_inventory(variants, changes, lines):
    for pk, variant in variants.items():
        variant.stock_qty_base += changes[pk]
        if not 0 <= variant.stock_qty_base < (variant.pack_size or 1) * 10**10:
            raise ValidationError('This change would put stock outside the available range. Check stock already used.')
        fields = ['stock_qty_base']
        if pk in lines:
            item = lines[pk]
            variant.cost_price = item.effective_unit_cost
            fields.append('cost_price')
            for source, target in [('selling_price', 'selling_price'), ('mfg_date', 'mfg_date'), ('expiry_date', 'exp_date')]:
                if getattr(item, source) is not None:
                    setattr(variant, target, getattr(item, source))
                    fields.append(target)
        variant.save(update_fields=fields)


@transaction.atomic
def save_bill(purchase, data, files, default_gst):
    header = BillForm(data, files)
    if not header.is_valid():
        raise ValidationError(next(iter(header.errors.values()))[0])
    raw_ids = data.getlist('variant_id[]')
    if not raw_ids or not all(x.isdecimal() and len(x) <= 18 for x in raw_ids):
        raise ValidationError('Please select a medicine for every item.')
    ids = list(map(int, raw_ids))
    if len(set(ids)) != len(ids):
        raise ValidationError('Please add each medicine only once in a purchase.')
    columns = {key: data.getlist(key + '[]') or [''] * len(ids) for key in LineForm.base_fields}
    if any(len(values) != len(ids) for values in columns.values()):
        raise ValidationError('Check the missing item details.')
    variants, changes = lock_inventory(purchase, ids)
    lines = {}
    for index, pk in enumerate(ids):
        if pk not in variants or not variants[pk].medicine.is_active:
            raise ValidationError('Choose an active medicine.')
        line = make_line(variants[pk], {k: v[index] for k, v in columns.items()}, default_gst)
        lines[pk] = line
        changes[pk] += line.total_units
    apply_inventory(variants, changes, lines)
    purchase.vendor = header.cleaned_data['vendor']
    purchase.invoice_no = header.cleaned_data['invoice_no']
    purchase.date = header.cleaned_data['invoice_date'] or timezone.localdate()
    if header.cleaned_data['bill']:
        purchase.bill = header.cleaned_data['bill']
    purchase.status = 'received'
    purchase.total_amount = sum(line.final_amount for line in lines.values())
    purchase.save()
    purchase.items.all().delete()
    for line in lines.values():
        line.purchase = purchase
    PurchaseItem.objects.bulk_create(lines.values())
