from django.db import migrations


def assign_default_doctor(apps, schema_editor):
    InnerMember = apps.get_model('doctor', 'InnerMember')
    Appointment = apps.get_model('appointment', 'Appointment')
    Visit = apps.get_model('appointment', 'Visit')

    doctor = InnerMember.objects.filter(
        role='doctor', is_default_doctor=True
    ).order_by('pk').first()
    if doctor is None:
        doctor = InnerMember.objects.filter(
            role='doctor', user__is_active=True
        ).order_by('pk').first()
    if doctor is None:
        return

    Appointment.objects.filter(doctor__isnull=True).update(doctor_id=doctor.pk)
    Visit.objects.filter(doctor__isnull=True).update(doctor_id=doctor.pk)


class Migration(migrations.Migration):
    dependencies = [
        ('appointment', '0028_alter_labdocument_file_alter_patientolddocument_file_and_more'),
        ('doctor', '0015_alter_innermember_profile_picture'),
    ]

    operations = [
        migrations.RunPython(assign_default_doctor, migrations.RunPython.noop),
    ]
