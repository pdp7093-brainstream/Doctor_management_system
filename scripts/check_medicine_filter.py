"""Run with a desktop display. Verify the searchable desktop picker and native mobile field."""
import argparse
import shutil
import tempfile
import threading
from pathlib import Path
from wsgiref.simple_server import make_server

from playwright.sync_api import sync_playwright

from ui_check import QuietRequestHandler, prepare_django


def mouse_click(page, selector):
    box = page.locator(selector).bounding_box()
    assert box, f'{selector} is not visible'
    page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)


def check(page, url, type_id, screenshot):
    page.goto(url)
    page.bring_to_front()
    panel = page.locator('#filterPanel')
    select = page.locator('#filterType')
    mouse_click(page, '#filterToggleBtn')
    index = select.locator('option').all_text_contents().index('Bhasma (15)')
    page.evaluate('''() => {
        const panel = document.getElementById('filterPanel');
        if (panel._filterPanelObserver) throw Error('Unexpected shared filter observer');
        window.escapedEvents = [];
        for (const name of ['click', 'mouseup']) {
            document.addEventListener(name, e => {
                if (panel.contains(e.target)) escapedEvents.push(name);
            });
        }
    }''')
    before = panel.get_attribute('style')
    field = page.locator('#typeSearch')
    for query, expected in [('bhas', 'Bhasma (15)'), ('all types', 'All types')]:
        mouse_click(page, '#typeSearch')
        page.keyboard.type(query)
        assert page.locator('#typeOptions [role=option]:visible').all_text_contents() == [expected]
        mouse_click(page, '#typeOptions [role=option]:visible')
        assert field.input_value() == expected
    mouse_click(page, '#typeSearch')
    page.wait_for_timeout(800)
    assert panel.is_visible() and page.locator('#typeOptions').is_visible()
    assert not select.is_visible()
    assert field.evaluate('s => document.activeElement === s')
    assert panel.get_attribute('style') == before
    assert page.evaluate('escapedEvents') == []
    if screenshot:
        page.screenshot(path=screenshot)
    print('PASS 1366x768: searchable picker open, Type focused, panel visible and stable after 800 ms')

    for _ in range(index):
        page.keyboard.press('ArrowDown')
    page.keyboard.press('Enter')
    page.wait_for_timeout(500)
    assert panel.is_visible()
    assert select.locator('option:checked').inner_text() == 'Bhasma (15)'
    assert page.evaluate('escapedEvents') == []
    assert panel.get_attribute('style') == before
    print('PASS ArrowDown + Enter: Bhasma (15) selected, panel still visible')
    page.locator('#filterPanel [type=submit]').click()
    page.wait_for_url(f'**/medicine/?*type={type_id}&*')
    rows = page.locator('.medicine-main-row')
    assert rows.count() == 15
    assert all(name.startswith('Bhasma sample') for name in rows.locator('.dc-name').all_text_contents())
    print('PASS Apply: 15 Bhasma results')

    page.locator('#filterToggleBtn').click()
    with page.expect_navigation():
        page.locator('#filterResetBtn').click()
    assert select.input_value() == ''
    assert rows.count() == 16
    print('PASS Reset: all 16 sample medicines visible')

    for width in [1366, 768, 375]:
        page.set_viewport_size({'width': width, 'height': 768})
        trigger = page.locator('#filterToggleBtn')
        trigger.click()
        assert select.is_visible() == (width < 768)
        assert field.is_visible() == (width >= 768)
        trigger.click()
        assert panel.is_visible()
        page.keyboard.press('Tab')
        page.keyboard.press('Tab')
        before = panel.get_attribute('style')
        page.evaluate("""() => {
            window.dispatchEvent(new Event('resize'));
            window.dispatchEvent(new Event('scroll'));
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
        assert panel.is_visible()
        assert panel.get_attribute('style') == before
        page.keyboard.press('Escape')
        assert not panel.is_visible()
        trigger.click()
        page.locator('#closeFilterPanel').click()
        assert not panel.is_visible()
        trigger.click()
        page.mouse.click(5, 5)
        assert not panel.is_visible()
        print(f'PASS {width}px: focus and viewport events, Escape, X and outside press')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--screenshot', type=Path, help='Save Chrome viewport with the searchable picker focused')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        user = prepare_django(root / 'test.sqlite3', root / 'media')
        from django.conf import settings
        from django.core.wsgi import get_wsgi_application
        from django.test import Client
        from medicine.models import Medicine, MedicineType

        kind = MedicineType.objects.get(name='Bhasma')
        Medicine.objects.bulk_create([
            Medicine(name=f'Bhasma sample {i}', short_name=f'B{i}', medicine_type=kind)
            for i in range(15)
        ])
        Medicine.objects.create(name='Tablet sample', short_name='T1',
                                medicine_type=MedicineType.objects.get(name='Tablet'))
        client = Client()
        client.force_login(user, backend='django.contrib.auth.backends.ModelBackend')
        with make_server('127.0.0.1', 0, get_wsgi_application(), handler_class=QuietRequestHandler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with sync_playwright() as pw:
                    chrome = shutil.which('google-chrome') or shutil.which('google-chrome-stable')
                    assert chrome, 'Google Chrome is required'
                    browser = pw.chromium.launch(executable_path=chrome, headless=False)
                    print('Headed Google Chrome', browser.version)
                    context = browser.new_context(viewport={'width': 1366, 'height': 768})
                    key = settings.SESSION_COOKIE_NAME
                    context.add_cookies([{'name': key, 'value': client.cookies[key].value,
                                          'domain': '127.0.0.1', 'path': '/'}])
                    page = context.new_page()
                    check(page, f'http://127.0.0.1:{server.server_port}/medicine/', kind.pk, args.screenshot)
                    browser.close()
            finally:
                server.shutdown()


if __name__ == '__main__':
    main()
