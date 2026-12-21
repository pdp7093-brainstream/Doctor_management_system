from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('appointment', '0029_assign_default_doctor_to_unassigned')]

    operations = [
        migrations.AddField(
            model_name='visit',
            name='weight_kg',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True),
        ),
        migrations.AddField(
            model_name='visit',
            name='next_visit_date',
            field=models.DateField(blank=True, null=True),
        ),
    ]
