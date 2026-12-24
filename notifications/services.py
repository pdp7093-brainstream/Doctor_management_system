from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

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
    kind = Notification.Kind.OUT_OF_STOCK if int(variant.stock) == 0 else Notification.Kind.LOW_STOCK
    notify(kind, panel_users(kind), kind.label,
           f'{variant.medicine.name} ({variant.power}) has {variant.stock} units left.',
           reverse('medicine:manage_medicine') + f'?restock={variant.pk}',
           important=True, dedupe_key=key)
