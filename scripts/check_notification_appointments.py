"""Browser regression test for appointment links, bell reads and inbox actions."""

import shutil
import tempfile
import threading
from datetime import time, timedelta
from pathlib import Path
from wsgiref.simple_server import make_server

from playwright.sync_api import expect, sync_playwright
from ui_check import QuietRequestHandler, prepare_django


def check(directory):
    user = prepare_django(directory / 'test.sqlite3', directory / 'media')
    from django.conf import settings
    from django.core.wsgi import get_wsgi_application
    from django.test import Client
    from django.urls import reverse
    from django.utils import timezone
    from appointment.models import Appointment
    from doctor.hashid import encode_id
    from notifications.emails import appointment_email

    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    today = timezone.localdate()
    patient = type(user).objects.create_user('browser-patient').patient
    # The linked appointment deliberately isn't on page one.
    for day in range(11):
        appointment = Appointment.objects.create(
            patient=patient, doctor=user.innermember, time_slot=time(10),
            appointment_date=today + timedelta(days=day), notes=f'Visit number {day}',
        )
        if day == 0:
            target = appointment
    appointment_email(appointment, 'booking_requested')
    appointment_email(target, 'booking_requested')
    client = Client()
    client.force_login(user)
    cookie = settings.SESSION_COOKIE_NAME
    chrome = shutil.which('chromium') or shutil.which('google-chrome') or shutil.which('chromium-browser')
    with make_server('127.0.0.1', 0, get_wsgi_application(), handler_class=QuietRequestHandler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=chrome)
                page = browser.new_page()
                page.context.add_cookies([dict(name=cookie, value=client.cookies[cookie].value, url=base)])
                page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base + '/') else route.abort())
                inbox = base + reverse('notifications:inbox')
                page.goto(inbox)
                expect(page.locator('#bellBadge')).to_have_text('2')
                page.click('#bellBtn')
                page.locator('#bellAlertList [data-kind=appointment_request]').first.click()
                expect(page.locator('#appointmentDetailDialog .ad-body')).to_contain_text('Visit number 0')
                expect(page.locator('#appointmentStatus')).to_have_value('all')
                expect(page.locator('#bellBadge')).to_have_text('1')
                page.goto(base + reverse('appointment:manage_appointments') + '?open=' + encode_id(999999))
                expect(page.get_by_text('Appointment not found', exact=True)).to_be_visible()
                page.goto(inbox)
                page.locator('.notice-list .notice-row').last.click()
                expect(page.locator('#bellBadge')).to_have_text('0')
                page.click('#noticeDetail [data-reject-appointment]')
                page.fill('#appointmentRejectReason', 'Clinic closed')
                page.click('#rejectAppointmentSubmit')
                expect(page.locator('.notice-list .notice-handled').first).to_contain_text('Rejected by Clinic')
                browser.close()
        finally:
            server.shutdown()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as temp:
        check(Path(temp))
    print('Appointment notification browser checks passed')
