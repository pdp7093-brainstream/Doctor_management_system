"""Course materials are dispensed independently of the number of sessions."""
import json
from decimal import Decimal

from django.db import transaction

from appointment.mixes import move_stock
from billing.models import Bill
from medicine.doses import amount
from medicine.models import MedicineVariant
from .models import PrescriptionTherapy, TherapyBillItem, TherapyMaterial


def parse_materials(raw):
    try:
        rows = json.loads(raw)
        if not isinstance(rows, list):
            raise ValueError
        result = {}
        for row in rows:
            key = int(row['id'])
            if not 0 < key < 2**63:
                raise ValueError
            packs = amount(row['packs'])
            price = None if row.get('price', '') == '' else amount(row['price'])
            if key in result or not packs or packs.as_tuple().exponent < -4:
                raise ValueError
            if price is not None and price.as_tuple().exponent < -2:
                raise ValueError
            if not isinstance(row.get('deduct', True), bool):
                raise ValueError
            result[key] = (packs, price, row.get('deduct', True))
        return result
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError('Choose distinct materials, positive packs and a valid price.') from exc


def snapshot(course):
    return [{'label': row.label, 'amount': str(row.amount)}
            for row in course.materials.select_related('medicine__medicine')]


def material_total(lines):
    return sum((Decimal(line['amount']) for line in lines), Decimal(0))


@transaction.atomic
def create_therapy_line(*, prescription_therapy, amount, **fields):
    course = PrescriptionTherapy.objects.select_for_update().get(pk=prescription_therapy.pk)
    lines = [] if course.therapy_bill_items.exists() else snapshot(course)
    return TherapyBillItem.objects.create(
        prescription_therapy=course, material_lines=lines,
        amount=amount + material_total(lines), **fields,
    )


def refresh_material_charge(course):
    line = course.therapy_bill_items.select_for_update().order_by('pk').first()
    if not line:
        return
    bill = Bill.objects.select_for_update().get(pk=line.bill_id)
    if bill.payment_status != 'unpaid' or bill.is_archived:
        return
    lines = snapshot(course)
    if line.material_lines == lines:
        return
    delta = material_total(lines) - material_total(line.material_lines)
    line.material_lines = lines
    line.amount += delta
    line.save(update_fields=['material_lines', 'amount'])
    bill.subtotal += delta
    bill.save(update_fields=['subtotal'])


@transaction.atomic
def sync_materials(course, requested, dispense):
    existing = {m.medicine_id: m for m in course.materials.select_for_update()}
    if requested is None:
        requested = {k: (m.packs, m.price_override, m.should_deduct) for k, m in existing.items()}
    if not requested and not existing:
        return
    variants = MedicineVariant.objects.filter(pk__in=requested).select_related('medicine').in_bulk()
    for key in sorted(existing.keys() | requested.keys()):
        row = existing.get(key)
        if key not in requested:
            if row.deducted_base:
                move_stock(key, row.deducted_base, row.pack_unit, restore=True)
            row.delete()
            continue
        variant = variants.get(key)
        if not variant or (not row and not variant.medicine.is_active):
            raise ValueError('Choose an available therapy material.')
        if not row:
            row = TherapyMaterial(therapy_item=course, medicine=variant, pack_size=variant.pack_size or 1,
                                  pack_unit=variant.pack_unit, unit_price=variant.selling_price)
        row.packs, row.price_override, row.should_deduct = requested[key]
        if row.amount > Decimal('99999999.99'):
            raise ValueError('Material cost exceeds the billing limit.')
        target = row.packs * row.pack_size if dispense and row.should_deduct else Decimal(0)
        delta = target - row.deducted_base
        if delta:
            move_stock(key, abs(delta), row.pack_unit, restore=delta < 0)
        row.deducted_base = target
        row.save()
    refresh_material_charge(course)
