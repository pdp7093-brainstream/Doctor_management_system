from django.db import migrations


def expand_existing_pages(apps, schema_editor):
    Page = apps.get_model('doctor', 'CaseFilePage')
    alias = schema_editor.connection.alias
    groups = list(Page.objects.using(alias).filter(is_legacy=True)
                  .values_list('patient_id', 'family_member_id').distinct())
    for patient_id, member_id in groups:
        pages = list(Page.objects.using(alias).filter(
            patient_id=patient_id, family_member_id=member_id, is_legacy=True,
        ).order_by('page_number', 'pk'))
        if not pages:
            continue
        offset = max(page.page_number for page in pages) + len(pages) + 1
        for page in pages:
            page.page_number += offset
            page.save(update_fields=['page_number'], using=alias)
        for sheet_number, page in enumerate(pages, 1):
            page.page_number = sheet_number * 2 - 1
            page.sheet_number = sheet_number
            page.side = 'front'
            page.is_legacy = False
            page.save(update_fields=['page_number', 'sheet_number', 'side', 'is_legacy'], using=alias)
            Page.objects.using(alias).create(
                patient_id=patient_id,
                family_member_id=member_id,
                page_number=sheet_number * 2,
                sheet_number=sheet_number,
                side='back',
                is_legacy=False,
                created_by_id=page.created_by_id,
            )


class Migration(migrations.Migration):
    dependencies = [
        ('doctor', '0021_casefilepage_two_sided'),
    ]

    operations = [
        migrations.RunPython(expand_existing_pages, migrations.RunPython.noop),
    ]
