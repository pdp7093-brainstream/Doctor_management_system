"""Clinic-local course times. Only pending sessions may be moved."""
from datetime import date, datetime, time, timedelta
import json

from django.db import connection
from django.utils import timezone

from .models import TherapySession

DAY = timedelta(days=1)


def session_date(first, frequency, index):
    if frequency == 'twice_week':
        offset = 7 * (index // 2) + 3 * (index % 2)
    else:
        offset = {'daily': 1, 'alternate': 2, 'weekly': 7}[frequency] * index
    return first + timedelta(days=offset)


def end_time(start, duration):
    return (datetime.combine(date.min, start) + timedelta(minutes=duration)).time()


def time_label(start, end):
    fmt = '%I:%M' if (start.hour < 12) == (end.hour < 12) and end > start else '%I:%M %p'
    return start.strftime(fmt).lstrip('0') + '–' + end.strftime('%I:%M %p').lstrip('0')


def parse_start(raw):
    value = time.fromisoformat(raw)
    if value.tzinfo or value.minute % 15 or value.second or value.microsecond:
        raise ValueError
    return value


def parse_plan(data, first, count, frequency, default_duration):
    try:
        start = parse_start(data['start'])
        duration = int(str(data.get('duration', default_duration)))
        rows = data.get('rows')
        if not first or not 1 <= duration <= 1439 or not 1 <= count <= 60:
            raise ValueError
        if rows is None:
            rows = [{'date': session_date(first, frequency, index).isoformat(), 'start': data['start']}
                    for index in range(count)]
        if len(rows) != count:
            raise ValueError
        slots = []
        for row in rows:
            day = date.fromisoformat(row['date'])
            if not 1 < day.year < 9999:
                raise ValueError
            # The database, not the browser, decides whether a row is locked.
            begin = parse_start(row['start']) if row['start'] else None
            slots.append((day, begin, end_time(begin, duration) if begin else None))
        return dict(start=start, duration=duration, slots=slots, confirmed=data.get('confirmed') is True)
    except (AttributeError, KeyError, ValueError, TypeError, OverflowError) as exc:
        raise ValueError('Check the schedule dates, duration and 15-minute start times.') from exc


def interval(day, start, end):
    return datetime.combine(day, start), datetime.combine(day + DAY if end <= start else day, end)


def patient_name(visit):
    member = visit.appointment.family_member if visit.appointment else None
    user = visit.patient.user
    return member.name if member else user.get_full_name() or user.username


def check_plans(visit, courses, plans, *, saving=False):
    """Validate proposed slots against the clinic and the other courses in this form."""
    if saving and connection.vendor == 'postgresql':
        # An empty time range has no rows to lock. Serialize the final clinic-wide check.
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(745231, 1)')
    proposed, warnings, days = [], [], set()
    today = timezone.localdate()
    for index, (pk, name, plan) in enumerate(plans):
        warnings.append([])
        course = courses.get(pk)
        if pk and not course:
            raise ValueError('This therapy has changed. Reload the prescription.')
        records = {r.session_no: r for r in course.session_records.all()} if course else {}
        for number, slot in enumerate(plan['slots'], 1):
            previous = records.get(number)
            if previous and previous.status != TherapySession.STATUS_SCHEDULED:
                continue
            day, start, end = slot
            if not start:
                raise ValueError('Choose a start time for every scheduled session.')
            changed = not previous or slot != (previous.date, previous.start_time, previous.end_time)
            warn = not saving or (changed and not plan['confirmed'])
            if warn and day < today:
                warnings[index].append(f'Session {number} on {day:%d %b %Y} is in the past.')
            begin, finish = interval(day, start, end)
            days.update((day - DAY, day, day + DAY))
            proposed.append((index, number, begin, finish, name, warn))
    if not days:
        return warnings
    other = TherapySession.objects.filter(
        date__in=days, start_time__isnull=False, end_time__isnull=False,
    ).exclude(status=TherapySession.STATUS_MISSED).exclude(
        prescription_therapy__status='cancelled',
    ).exclude(
        prescription_therapy_id__in=courses.keys(), status=TherapySession.STATUS_SCHEDULED,
    ).select_related('prescription_therapy__therapy', 'prescription_therapy__prescription__visit__patient__user',
                     'prescription_therapy__prescription__visit__appointment__family_member')
    occupied = []
    for record in other:
        course = record.prescription_therapy
        occupied.append((*interval(record.date, record.start_time, record.end_time),
                         patient_name(course.prescription.visit), course.therapy.name))
    current = patient_name(visit)
    for index, number, begin, finish, name, warn in proposed:
        if not warn:
            continue
        def report(start, end, patient, therapy):
            if begin < end and start < finish:
                warnings[index].append(
                    f'Session {number} overlaps {patient} · {therapy} on {start:%d %b} '
                    f'{time_label(start.time(), end.time())}.'
                )
        for entry in occupied:
            report(*entry)
        for i, n, start, end, therapy, _ in proposed:
            if (i, n) != (index, number) and not (saving and i != index and plans[i][2]['confirmed']):
                report(start, end, current, therapy)
    return warnings


def preview(visit, raw):
    try:
        values = json.loads(raw)
        plans = [(int(row['id']) if row['id'] else None, row['name'],
                  parse_plan(row, date.fromisoformat(row['date']), len(row['rows']), row['frequency'], 45))
                 for row in values]
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError('Check all session dates and times.') from exc
    courses = {c.pk: c for c in visit.prescription.therapies.prefetch_related('session_records')} if hasattr(visit, 'prescription') else {}
    return check_plans(visit, courses, plans)


def save_plan(course, plan):
    records = {s.session_no: s for s in course.session_records.select_for_update()}
    for number, (day, start, end) in enumerate(plan['slots'], 1):
        session = records.get(number)
        if session and session.status != TherapySession.STATUS_SCHEDULED:
            continue
        if not session:
            session = TherapySession(prescription_therapy=course, session_no=number,
                                     status=TherapySession.STATUS_SCHEDULED)
        session.date, session.start_time, session.end_time = day, start, end
        session.save()
    course.session_records.filter(status=TherapySession.STATUS_SCHEDULED, session_no__gt=len(plan['slots'])).delete()
