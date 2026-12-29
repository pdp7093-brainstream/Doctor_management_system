from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from medicine import doses
from .models import Notification


def panel_users(kind):
    roles = ['doctor'] if kind == Notification.Kind.STAFF_CREATED else ['doctor', 'biller']
    return get_user_model().objects.filter(is_active=True, innermember__role__in=roles)


@transaction.atomic
def notify(kind, recipients, title, body, url, important=False, dedupe_key=None, appointment=None):
    values = dict(kind=kind, title=title, body=body, url=url, is_important=important, appointment=appointment)
    if not dedupe_key:
        Notification.objects.bulk_create([Notification(recipient=user, **values) for user in recipients])
        return
    for user in recipients:
        item, created = Notification.objects.select_for_update().get_or_create(
            recipient=user, dedupe_key=dedupe_key, resolved_at=None, defaults=values,
        )
        if not created:
            # A quantity change alone should not undo a user's read action.
            changes = values.copy()
            if item.kind != kind or item.cleared_at:
                changes.update(read_at=None, cleared_at=None, created_at=timezone.now())
            Notification.objects.filter(pk=item.pk).update(**changes)


def stock_changed(variant, restored):
    key = f'low_stock:variant:{variant.pk}'
    if restored:
        Notification.objects.filter(dedupe_key=key, resolved_at=None).update(resolved_at=timezone.now())
        return
    kind = Notification.Kind.OUT_OF_STOCK if variant.stock == 0 else Notification.Kind.LOW_STOCK
    notify(kind, panel_users(kind), kind.label,
           f'{variant.medicine.name} · {_stock_left_text(variant)}',
           reverse('medicine:manage_medicine') + f'?restock={variant.pk}',
           important=True, dedupe_key=key)


def _stock_left_text(variant):
    stock = doses.number(variant.stock)
    if variant.unit in variant.PACK_NAMES:
        pack_name = variant.pack_name if variant.stock == 1 else variant.pack_plural
        contents = (f' ({doses.number(variant.pack_size)} {variant.pack_unit})'
                    if variant.pack_size and variant.pack_unit else '')
        return f'{stock} {pack_name} left{contents}'
    if variant.pack_size and variant.pack_unit:
        return f'{doses.number(variant.stock_qty_base)} {variant.pack_unit} left'
    pack_name = variant.pack_name if variant.stock == 1 else variant.pack_plural
    return f'{stock} {pack_name} left'
