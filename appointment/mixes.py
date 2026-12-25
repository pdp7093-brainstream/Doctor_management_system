import json
from decimal import Decimal, ROUND_HALF_UP

from medicine import doses
from medicine.models import MedicineVariant
from .models import PrescriptionMix, PrescriptionMixItem


def save_mix(rx, item_id, position, raw, slots, unit, days, meal, anupana, notes, deduct, *, continued_from=None):
    mix = PrescriptionMix(prescription=rx, continued_from=continued_from)
    if item_id:
        mix = PrescriptionMix.objects.select_for_update().get(pk=int(item_id), prescription=rx)
        if mix.dose_locked:
            mix.position = position
            if not mix.was_deducted:
                mix.should_deduct = deduct
            mix.save(update_fields=['position', 'should_deduct'])
            return mix

    data = json.loads(raw)
    parts = data['parts']
    if not isinstance(parts, list) or len(parts) < 2:
        raise ValueError('Choose at least two ingredients.')
    amounts = [doses.amount(s or '0') for s in slots]
    if not any(amounts) or unit not in MIX_UNITS or not 0 < int(days) <= 2147483647 or meal not in dict(mix.SEVAN_KAAL_CHOICES):
        raise ValueError('Check the mix dose, timing and duration.')
    mix.name = data['name'].strip()[:100] or f'Mix {position + 1}'
    mix.hide_on_print = data['hidden'] is True
    mix.dosage = '-'.join(map(doses.number, amounts)) + f' ({meal})'
    mix.dose_unit, mix.days, mix.sevan_kaal = unit, int(days), meal
    mix.anupana, mix.notes = anupana[:100], notes
    mix.position, mix.should_deduct, mix.quantity = position, deduct, 1
    variants = MedicineVariant.objects.filter(
        medicine__is_active=True, pk__in=[int(p['id']) for p in parts]
    ).in_bulk()
    if len(variants) != len(parts):
        raise ValueError('Choose distinct available ingredients.')
    rows = []
    total = Decimal(0)
    for part in parts:
        variant = variants[int(part['id'])]
        qty = doses.amount(part['quantity'])
        if not qty or variant.pack_unit not in ('g', 'ml') or not variant.pack_size or variant.pack_size <= 0:
            raise ValueError('Enter positive quantities and configure pack contents in g or ml.')
        total += variant.selling_price * qty / variant.pack_size
        rows.append(PrescriptionMixItem(medicine=variant, quantity=qty,
                                        unit=variant.pack_unit, pack_size=variant.pack_size))
    mix.price_override = data.get('price', '') != ''
    if mix.price_override:
        total = doses.amount(data['price'])
    if total > Decimal('999999.99'):
        raise ValueError('Mix price exceeds the billing limit.')
    mix.price = total.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    mix.save()
    mix.ingredients.all().delete()
    for row in rows:
        row.mix = mix
    PrescriptionMixItem.objects.bulk_create(rows)
    return mix


MIX_UNITS = ('tsp', 'g', 'ml', 'mg', 'ratti', 'masha')


def move_stock(variant_id, quantity, unit, *, restore=False):
    variant = MedicineVariant.objects.select_for_update().get(pk=variant_id)
    if unit != variant.pack_unit:
        raise ValueError(f'Check pack contents for {variant.medicine.name}.')
    if not restore and quantity > variant.stock_qty_base:
        raise ValueError(f'Insufficient stock for {variant.medicine.name}.')
    variant.stock_qty_base += quantity if restore else -quantity
    variant.save(update_fields=['stock_qty_base'])


def move_mix(mix, *, restore=False):
    for part in mix.ingredients.order_by('medicine_id'):
        move_stock(part.medicine_id, part.quantity, part.unit, restore=restore)


def dispense_item(item):
    if not item.medicine_variant_id:
        move_mix(item.mix)
        return
    if not item.quantity:
        raise ValueError('Enter a quantity before dispensing.')
    amount = None
    if not item.quantity_override and item.pack_size:
        amount = doses.convert(sum(item.dose_parts) * item.days, item.dose_unit, item.pack_unit)
    if amount is None:
        amount = item.quantity * (item.pack_size or Decimal(1))
    move_stock(item.medicine_variant_id, amount, item.pack_unit)
