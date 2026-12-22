from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from notifications.models import Notification


class Command(BaseCommand):
    help = 'Delete notifications cleared or resolved more than 60 days ago.'

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=60)
        count, _ = Notification.objects.filter(
            Q(cleared_at__lt=cutoff) | Q(resolved_at__lt=cutoff)
        ).delete()
        self.stdout.write(f'Deleted {count} notifications.')
