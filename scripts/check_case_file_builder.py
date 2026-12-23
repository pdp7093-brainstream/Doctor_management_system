"""Exercise real A4 measurements, save and move against an isolated test database."""
import tempfile
import threading
from datetime import time, timedelta
from pathlib import Path
from wsgiref.simple_server import make_server

from playwright.sync_api import expect, sync_playwright

from ui_check import QuietRequestHandler, prepare_django


def seed(doctor):
    from django.contrib.auth.models import User
    from django.utils import timezone
    from appointment.models import Appointment, Prescription, PrescriptionItem, Visit

    patient = User.objects.create_user('case-file-example', first_name='Rakesh', last_name='Rathod').patient
    patient.phone = '+919000000000'
    patient.case_no = '001'
    patient.dob = timezone.localdate() - timedelta(days=35 * 365 + 10)
    patient.save()
    source, full = [patient.case_file_pages.create(page_number=n) for n in (1, 2)]
    for index in range(8):
        appointment = Appointment.objects.create(
            patient=patient, doctor=doctor, status='completed', time_slot=time(10),
            appointment_date=timezone.localdate() - timedelta(days=8 - index),
        )
        visit = Visit.objects.create(
            patient=patient, doctor=doctor, appointment=appointment, visted_status='completed',
            symptoms='Sample symptoms ' * 20, diagnosis='Example diagnosis ' * 20,
            next_visit_date=timezone.localdate(),
        )
        rx = Prescription.objects.create(visit=visit, pathya='Example advice')
        PrescriptionItem.objects.create(prescription=rx, dosage='1-0-1-0', days=7)
        (source if index < 4 else full).entries.create(visit=visit)
    source.last_printed_at = timezone.now()
    source.save(update_fields=['last_printed_at'])
    return patient


def check(page, url):
    alerts = []

    def dismiss(dialog):
        alerts.append(dialog.message)
        dialog.dismiss()

    page.on('dialog', dismiss)
    page.route('https://**/*', lambda route: route.abort())
    page.goto(url)
    page.evaluate('document.fonts.ready')
    save = page.locator('#cfSavePageBtn')
    banner = page.locator('#cfOverflowWarning')
    print(page.locator('#cfMeterLabel').inner_text(), banner.text_content().strip())
    expect(banner).to_contain_text('Visit 4')
    expect(save).to_be_disabled()
    expect(page.locator('.cf-move:not([hidden])')).to_have_count(4)
    page.locator('[data-filter="current"]').click()
    expect(page.locator('.cf-visit-card:visible')).to_have_count(4)
    page.locator('[data-filter="all"]').click()
    expect(page.locator('#cfSaveBar')).to_be_hidden()
    original = page.locator('#cfMeterLabel').inner_text()
    page.locator('[data-zoom="actual"]').click()
    expect(page.locator('#cfA4Sheet')).to_have_css('transform', 'none')
    page.locator('[data-zoom="fit"]').click()
    page.locator('.cf-visit-card.is-selected .cf-visit-title').first.click()
    expect(page.locator('#cfSaveBar')).to_be_visible()
    expect(save).to_be_in_viewport()
    page.locator('#cfDiscard').click()
    expect(page.locator('#cfMeterLabel')).to_have_text(original)
    expect(page.locator('#cfSaveBar')).to_be_hidden()
    print('PASS filter, whole-row selection, zoom and discard')
    # Repair one already overflowing page by removing a visit without moving it.
    page.locator('.cf-page-tab[data-page-number="2"]').click()
    expect(banner).to_contain_text('Visit 8')
    expect(save).to_be_disabled()
    page.get_by_label('Include Visit 8', exact=True).uncheck()
    expect(save).to_be_enabled()
    with page.expect_response('**/save/') as response:
        save.click()
    assert response.value.ok, response.value.text()
    page.reload()
    expect(page.get_by_label('Include Visit 8', exact=True)).to_be_enabled()
    expect(page.locator('.cf-page-tab[data-page-number="2"] .cf-overflow-badge')).to_have_count(0)
    print('PASS untick and save overflowing page')

    move = page.get_by_label('Move Visit 4 to another page')
    page.get_by_label('Actions for Visit 4', exact=True).click()
    move.select_option('2')
    assert alerts[-1] == 'Not enough space on Page 2', alerts
    expect(save).to_be_disabled()
    expect(page.locator('#cfA4Body .cf-box')).to_have_count(4)
    print('PASS overflow, disabled save, rejected move')

    page.get_by_label('Actions for Visit 4', exact=True).click()
    move.select_option('new')
    expect(page.locator('#cfA4Body .cf-box')).to_have_count(3)
    expect(save).to_be_enabled()
    expect(banner).to_be_hidden()
    expect(page.locator('.cf-page-tab.active .cf-print-badge')).to_have_attribute('title', 'Changed since last print')
    page.reload()
    expect(page.locator('.cf-page-tab[data-page-number="3"]')).to_be_visible()
    page.get_by_label('Include Visit 3', exact=True).uncheck()
    with page.expect_response('**/save/') as response:
        save.click()
    assert response.value.ok, response.value.text()
    page.reload()
    expect(page.locator('#cfA4Body .cf-box')).to_have_count(2)
    expect(page.get_by_label('Include Visit 3', exact=True)).to_be_enabled()
    print('PASS new page, printed badge, untick and save after reload')
    page.locator('.cf-page-tab[data-page-number="3"]').click()
    page.get_by_label('Actions for Visit 4', exact=True).click()
    page.get_by_label('Move Visit 4 to another page').select_option('1')
    expect(page.locator('.cf-page-tab[data-page-number="3"]')).to_have_count(0)
    expect(page.locator('#cfA4Body .cf-box')).to_have_count(3)
    print('PASS move to existing page and delete emptied page')
    page.set_viewport_size({'width': 390, 'height': 844})
    page.locator('[data-filter="free"]').click()
    expect(page.locator('.cf-visit-card:visible')).to_have_count(2)
    page.locator('[data-filter="current"]').click()
    page.locator('.cf-visit-card:visible .cf-dx').first.click()
    expect(page.locator('#cfSaveBar')).to_be_visible()
    expect(save).to_be_in_viewport()
    usage = page.locator('#cfMeterLabel').inner_text()
    page.locator('[data-pane-choice="preview"]').click()
    expect(page.locator('#cfA4Viewport')).to_be_visible()
    expect(save).to_be_in_viewport()
    expect(page.locator('#cfA4Body .cf-box')).to_have_count(2)
    expect(page.locator('#cfMeterLabel')).to_have_text(usage)
    page.locator('#cfDiscard').click()
    expect(page.locator('#cfA4Body .cf-box')).to_have_count(3)
    print('PASS mobile filters, tabs and discard')


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        user = prepare_django(root / 'case.sqlite3', root / 'media')
        from django.conf import settings
        from django.core.wsgi import get_wsgi_application
        from django.test import Client
        from django.urls import reverse
        from doctor.hashid import encode_id

        patient = seed(user.innermember)
        path = reverse('case_files:builder', args=[encode_id(patient.pk)])
        client = Client()
        client.force_login(user, backend='django.contrib.auth.backends.ModelBackend')
        with make_server('127.0.0.1', 0, get_wsgi_application(), handler_class=QuietRequestHandler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(channel='chrome')
                    page = browser.new_page(viewport={'width': 1366, 'height': 768})
                    base = f'http://127.0.0.1:{server.server_port}'
                    key = settings.SESSION_COOKIE_NAME
                    page.context.add_cookies([{'name': key, 'value': client.cookies[key].value, 'url': base}])
                    check(page, base + path)
                    browser.close()
            finally:
                server.shutdown()


if __name__ == '__main__':
    main()
