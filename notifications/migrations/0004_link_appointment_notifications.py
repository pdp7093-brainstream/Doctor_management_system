from django.db import migrations
from django.utils import timezone

from doctor.hashid import encode_id


def link_appointments(apps, schema_editor):
    db = schema_editor.connection.alias
    notices = apps.get_model('notifications', 'Notification').objects.using(db).filter(
        kind__in=['appointment_request', 'patient_cancelled'], appointment=None,
    )
    # Legacy notices had no key. Match the original body only when it is unique.
    candidates = dict.fromkeys(notices.values_list('body', flat=True))
    if not candidates:
        return
    appointments = apps.get_model('appointment', 'Appointment').objects.using(db)
    for appt in appointments.select_related('patient__user').iterator():
        user = appt.patient.user
        name = f'{user.first_name} {user.last_name}'.strip() or user.username
        slot = f'{appt.appointment_date:%d %b %Y} at {appt.time_slot:%I:%M %p}'
        for body in (f'{name} requested an appointment on {slot}.',
                     f'{name} cancelled the appointment on {slot}. The slot is free.'):
            if body in candidates:
                candidates[body] = (appt.pk, appt.status) if candidates[body] is None else False

    events = apps.get_model('notifications', 'EmailLog').objects.using(db)
    outcomes = {
        'appointment_confirmed': 'Confirmed by Clinic',
        'appointment_rejected': 'Rejected by Clinic',
        'appointment_cancelled': 'Cancelled by Clinic',
        'patient_cancelled_alert': 'Cancelled by Patient',
    }
    for body, match in candidates.items():
        if not match:
            continue
        pk, status = match
        rows = notices.filter(body=body)
        if status != 'pending':
            event = events.filter(appointment_id=pk, kind__in=outcomes).order_by('created_at').first()
            rows.filter(kind='appointment_request', resolved_at=None).update(
                resolved_at=event.created_at if event else timezone.now(),
                outcome=outcomes[event.kind] if event else status.capitalize(),
            )
        rows.update(appointment_id=pk, url=f'/appointment/manage_appointments/?open={encode_id(pk)}')


class Migration(migrations.Migration):
    dependencies = [('notifications', '0003_notification_appointment_notification_outcome')]
    operations = [migrations.RunPython(link_appointments, migrations.RunPython.noop)]
