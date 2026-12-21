import re

from django.db import migrations, models


def seed_case_numbers(apps, schema_editor):
    Patient = apps.get_model('accounts', 'Patient')
    Sequence = apps.get_model('accounts', 'CaseNumberSequence')
    database = schema_editor.connection.alias

    existing = list(Patient.objects.using(database).exclude(case_no='').values_list('case_no', flat=True))
    numeric_values = []
    for value in existing:
        match = re.fullmatch(r'([A-Za-z-]*)(\d+)', value.strip())
        if match:
            numeric_values.append((match.group(1), int(match.group(2)), len(match.group(2))))

    normalized_values = {}
    for value in existing:
        normalized_values.setdefault(value.casefold(), []).append(value)
    duplicates = [values for values in normalized_values.values() if len(values) > 1]
    if duplicates:
        sample = ', '.join(repr(values[0]) for values in duplicates[:10])
        raise RuntimeError(f'Duplicate Patient case_no values must be resolved before adding uniqueness: {sample}')

    prefix_counts = {}
    for prefix, _, _ in numeric_values:
        prefix_counts[prefix] = prefix_counts.get(prefix, 0) + 1
    prefix = max(prefix_counts, key=lambda candidate: (prefix_counts[candidate], max(
        number for found_prefix, number, _ in numeric_values if found_prefix == candidate
    ))) if prefix_counts else ''
    matching_values = [(number, width) for found_prefix, number, width in numeric_values if found_prefix == prefix]
    last_number = max((number for number, _ in matching_values), default=0)
    width = max((digits for _, digits in matching_values), default=1)
    Sequence.objects.using(database).update_or_create(
        pk=1,
        defaults={'last_number': last_number, 'number_width': width, 'prefix': prefix},
    )

    for patient in Patient.objects.using(database).filter(case_no='').order_by('created_at', 'pk').iterator():
        last_number += 1
        patient.case_no = f'{prefix}{last_number:0{width}d}'
        patient.save(using=database, update_fields=['case_no'])

    Sequence.objects.using(database).filter(pk=1).update(last_number=last_number)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [('accounts', '0013_invalidate_password_without_email')]

    operations = [
        migrations.CreateModel(
            name='CaseNumberSequence',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('last_number', models.PositiveBigIntegerField(default=0)),
                ('number_width', models.PositiveSmallIntegerField(default=1)),
                ('prefix', models.CharField(blank=True, default='', max_length=50)),
            ],
            options={'db_table': 'accounts_casenumbersequence'},
        ),
        migrations.RunPython(seed_case_numbers, noop_reverse),
        migrations.AddConstraint(
            model_name='patient',
            constraint=models.UniqueConstraint(fields=('case_no',), name='accounts_patient_case_no_uniq'),
        ),
    ]
