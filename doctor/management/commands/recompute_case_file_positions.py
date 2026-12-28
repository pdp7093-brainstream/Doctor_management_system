from django.core.management.base import BaseCommand
from django.db import transaction

from doctor.case_file_layout import layout_page
from doctor.models import CaseFileEntry, CaseFilePage


class Command(BaseCommand):
    help = (
        'Recompute printed_top_mm, printed_bottom_mm, and printed_until_mm '
        'for all case file pages from the canonical stacked layout.'
    )

    @transaction.atomic
    def handle(self, *args, **options):
        pages = CaseFilePage.objects.prefetch_related('entries__visit__appointment').order_by('pk')
        updated_pages = 0
        updated_entries = 0

        for page in pages:
            layout = layout_page(page)
            entries_by_id = {e.pk: e for e in page.entries.all()}
            page_changed = False

            for item in layout.printed_entries:
                entry = entries_by_id[item.entry_id]
                new_top = item.top_mm
                new_bottom = item.bottom_mm
                new_height = item.height_mm if item.height_known else entry.measured_height_mm
                changed = (
                    entry.printed_top_mm is None
                    or entry.printed_bottom_mm is None
                    or abs(entry.printed_top_mm - new_top) > 1e-4
                    or abs(entry.printed_bottom_mm - new_bottom) > 1e-4
                    or (
                        new_height is not None
                        and (entry.measured_height_mm is None or abs(entry.measured_height_mm - new_height) > 1e-4)
                    )
                )
                if changed:
                    entry.printed_top_mm = new_top
                    entry.printed_bottom_mm = new_bottom
                    if new_height is not None:
                        entry.measured_height_mm = new_height
                    entry.save(update_fields=['printed_top_mm', 'printed_bottom_mm', 'measured_height_mm'])
                    updated_entries += 1
                    page_changed = True

            new_until = layout.printed_until_mm
            until_changed = (
                (page.printed_until_mm is None) != (new_until is None)
                or (
                    new_until is not None
                    and page.printed_until_mm is not None
                    and abs(page.printed_until_mm - new_until) > 1e-4
                )
            )
            if until_changed or page_changed:
                page.printed_until_mm = new_until
                page.save(update_fields=['printed_until_mm', 'updated_at'])
                updated_pages += 1
                self.stdout.write(
                    f'Page {page.pk} (patient={page.patient_id}, family={page.family_member_id}, '
                    f'p#{page.page_number}): printed_until_mm={new_until}'
                )

        self.stdout.write(
            self.style.SUCCESS(
                f'Recomputed {updated_pages} page(s) and {updated_entries} entry position(s).'
            )
        )
