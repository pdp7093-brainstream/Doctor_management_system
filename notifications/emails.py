import logging
from time import perf_counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from ipaddress import ip_address
from urllib.parse import urlencode, urljoin, urlsplit

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import connections, transaction
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.tokens import patient_invite_token_generator
from clinic.models import ClinicSettings
from doctor.hashid import encode_id
from .mail_backend import sender_headers
from .models import EmailLog, EmailSettings, Notification
from .services import notify, panel_users

logger = logging.getLogger(__name__)
_origin = ContextVar('mail_origin', default='')
CLINIC = object()
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='notification-email')


def _run_delivery(deliver):
    try:
        deliver()
    except Exception:
        logger.exception('Unexpected email worker failure')
    finally:
        connections.close_all()


def _enqueue(deliver):
    _executor.submit(_run_delivery, deliver)



def site_origin(get_response):
    def middleware(request):
        started = perf_counter()
        token = _origin.set(request.build_absolute_uri('/'))
        try:
            return get_response(request)
        finally:
            _origin.reset(token)
            if request.method == 'POST' and getattr(request.resolver_match, 'view_name', '') == 'appointment:appointment':
                logger.info("booking request_ms=%.2f", (perf_counter() - started) * 1000)
    return middleware


def _logo_url(clinic):
    site = (getattr(settings, 'SITE_URL', '') or clinic.website or '').strip()
    if not site:
        return ''
    if '://' not in site:
        site = 'https://' + site
    try:
        parsed = urlsplit(site)
        host = (parsed.hostname or '').rstrip('.')
    except ValueError:
        return ''
    if parsed.scheme not in ('https', 'http') or not host:
        return ''
    try:
        if not ip_address(host).is_global:
            return ''
    except ValueError:
        if '.' not in host or host.endswith(('.localhost', '.local')):
            return ''
    return urljoin(site, static('assets/img/email-logo.png'))


def send(kind, to, context, appointment=None, *, on_failure=None):
    """Return whether delivery was scheduled. EmailLog records the final outcome."""
    appointment_id = appointment.pk if appointment else None
    context = context.copy()
    origin = getattr(settings, "SITE_URL", "") or _origin.get()

    def deliver():
        started = perf_counter()
        status = EmailLog.Status
        recipient = ''
        subject = error = ''
        outcome = status.FAILED
        try:
            if to is not CLINIC:
                recipient = (to or '').strip()
            clinic = ClinicSettings.get()
            if to is CLINIC:
                recipient = (clinic.email or '').strip()
            site = origin or clinic.website or 'http://localhost:8000'
            address = ', '.join(filter(None, [clinic.address, clinic.city, clinic.state, clinic.pincode]))
            appointments_url = urljoin(site, reverse('appointment:manage_appointments'))
            data = {
                'clinic': clinic, 'site_url': site, 'address': address,
                'maps_url': 'https://www.google.com/maps/search/?' + urlencode({
                    'api': 1, 'query': address or clinic.clinic_name,
                }),
                'portal_url': urljoin(site, reverse('dashboard')),
                'book_url': urljoin(site, reverse('appointment:appointment')),
                'appointments_url': appointments_url,
                'staff_url': appointments_url + '?status=pending',
                **context,
            }
            for key in ('medicine_url', 'set_password_url'):
                if data.get(key):
                    data[key] = urljoin(site, data[key])
            prefix = 'emails/' + kind
            if kind == 'password_reset':
                prefix = 'authentication/password_reset_email'
                subject_path = 'authentication/password_reset_subject.txt'
            else:
                subject_path = prefix + '_subject.txt'
            subject = ' '.join(render_to_string(subject_path, data).splitlines()).strip()
            if recipient:
                message = EmailMultiAlternatives(
                    subject, render_to_string(prefix + '.txt', data),
                    to=[recipient], **sender_headers(EmailSettings.current()),
                )
                if kind != 'reset_otp':
                    data['logo_url'] = _logo_url(clinic)
                    message.attach_alternative(render_to_string(prefix + '.html', data), 'text/html')
                sending = perf_counter()
                try:
                    sent = message.send()
                finally:
                    logger.info("email %s send_ms=%.2f", kind, (perf_counter() - sending) * 1000)
                if not sent:
                    raise RuntimeError('Mail backend returned zero deliveries')
                outcome = status.SENT
            else:
                outcome = status.SKIPPED
        except Exception as exc:
            error = f'{type(exc).__name__}: {exc}'[:2000]
            logger.warning('Email delivery failed for %s (%s)', kind, type(exc).__name__)
            if not recipient and to is not CLINIC:
                outcome = status.SKIPPED
        try:
            with transaction.atomic():
                EmailLog.objects.create(
                    kind=kind[:50], recipient=recipient[:254], subject=subject[:255],
                    status=outcome, error=error, appointment_id=appointment_id,
                )
        except Exception:
            logger.exception('Could not record email outcome for %s', kind)
        logger.info("email %s total_ms=%.2f", kind, (perf_counter() - started) * 1000)
        if outcome != status.SENT and on_failure:
            try:
                on_failure()
            except Exception:
                logger.exception('Could not clear notification timestamp for %s', kind)

    try:
        transaction.on_commit(lambda: _enqueue(deliver))
    except Exception:
        logger.exception('Cannot schedule %s', kind)
        return False
    return True


def appointment_email(appointment, kind):
    user = appointment.patient.user
    context = {
        'patient_name': user.get_full_name() or user.username,
        'date': appointment.appointment_date,
        'time': appointment.time_slot,
        'status': appointment.get_status_display(),
        'reason': appointment.cancellation_reason if kind in ('appointment_rejected', 'appointment_cancelled') else '',
    }
    if kind in ('booking_requested', 'patient_cancelled_alert'):
        booking = kind == 'booking_requested'
        event = Notification.Kind.APPOINTMENT_REQUEST if booking else Notification.Kind.PATIENT_CANCELLED
        action = reverse('appointment:manage_appointments')
        slot = f'{appointment.appointment_date:%d %b %Y} at {appointment.time_slot:%I:%M %p}'
        body = (f"{context['patient_name']} requested an appointment on {slot}." if booking else
                f"{context['patient_name']} cancelled the appointment on {slot}. The slot is free.")
        notify(event, panel_users(event), event.label, body, f'{action}?open={encode_id(appointment.pk)}',
               appointment=appointment)
    send(kind, CLINIC if kind == 'patient_cancelled_alert' else user.email, context, appointment)
    if kind == 'booking_requested':
        send('new_request_alert', CLINIC, context, appointment)


def staff_invite(user):
    event = Notification.Kind.STAFF_CREATED
    notify(event, panel_users(event), event.label,
           f'The staff account for {user.get_full_name() or user.username} is ready.',
           reverse('doctor:staff'))
    path = reverse('staff_password_setup', args=[
        urlsafe_base64_encode(force_bytes(user.pk)), patient_invite_token_generator.make_token(user),
    ])
    send('account_invite', user.email, {'username': user.username, 'set_password_url': path})


def low_stock(variant, timestamp):
    def clear_timestamp():
        type(variant).objects.filter(pk=variant.pk, low_stock_alert_sent_at=timestamp).update(
            low_stock_alert_sent_at=None,
        )

    send('low_stock', CLINIC, {
        'name': variant.medicine.name, 'power': variant.power, 'stock': variant.stock,
        'medicine_url': reverse('medicine:edit_medicine', args=[encode_id(variant.medicine_id)]),
    }, on_failure=clear_timestamp)
