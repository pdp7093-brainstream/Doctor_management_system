from decimal import Decimal


from medicine.models import MedicineVariant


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
