#!/usr/bin/env python3
"""Smoke-check doctor and public pages at desktop and phone widths."""

from __future__ import annotations

import os
import shutil
import argparse
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlparse
from wsgiref.simple_server import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(ROOT))
SCREENSHOT_DIR = ROOT / "ui_check"
VIEWPORTS = ((1366, 768), (320, 640))
PAGES = (
    "/doctor/dashboard/",
    "/appointment/manage_appointments/",
    "/appointment/add-appointment/",
    "/doctor/manage-patients/",
    "/doctor/add-patient/",
    "/medicine/",
    "/medicine/add/",
    "/medicine/low-stock/",
    "/medicine/purchases/",
    "/medicine/purchases/add/",
    "/doctor/staff/",
    "/doctor/leaves/",
    "/doctor/old-data/",
    "/expenses/add/",
    "/billing/",
    "/reports/export/",
    "/doctor/profile/",
    "/",
    "/about/",
    "/treatments/",
    "/feedback/",
    "/terms/",
)


class QuietRequestHandler(WSGIRequestHandler):
    def log_message(self, *_args):
        pass


def prepare_django(database_path: Path, media_path: Path):
    # Settings normally call read_env(.env). Disable it before importing settings.
    import environ

    environ.Env.read_env = staticmethod(lambda *_args, **_kwargs: None)

    os.environ["DJANGO_SETTINGS_MODULE"] = "doctor_mgmt.settings"
    os.environ["SECRET_KEY"] = "ui-check-ephemeral-key"
    os.environ["DEBUG"] = "true"
    os.environ["DB_NAME"] = "ui-check"
    os.environ["DB_USER"] = "ui-check"
    os.environ["DB_PASSWORD"] = "ui-check"
    os.environ["DB_HOST"] = "127.0.0.1"
    os.environ["DB_PORT"] = "5432"
    os.environ["ALLOWED_HOSTS"] = "127.0.0.1,localhost,testserver"

    import doctor_mgmt.settings as project_settings

    project_settings.DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": str(database_path),
            "OPTIONS": {"timeout": 30},
        }
    }
    project_settings.MEDIA_ROOT = str(media_path)

    import django

    django.setup()

    from django.core.management import call_command
    from django.contrib.auth import get_user_model
    from doctor.models import InnerMember
    from clinic.models import ClinicSettings

    call_command("migrate", interactive=False, verbosity=0, run_syncdb=True)
    ClinicSettings.objects.get_or_create(pk=1)

    doctor = (
        InnerMember.objects.filter(role="doctor")
        .select_related("user")
        .order_by("pk")
        .first()
    )
    if doctor is None:
        user = get_user_model().objects.create_user(
            username="ui-check-doctor",
            password="ui-check-only",
            email="ui-check@example.invalid",
            is_staff=True,
        )
        doctor = InnerMember.objects.create(user=user, role="doctor", is_owner=True)
    elif not doctor.is_owner:
        doctor.is_owner = True
        doctor.save(update_fields=["is_owner"])

    return doctor.user


def within_viewport(locator, width: int, height: int) -> bool:
    if locator.count() != 1:
        return False
    rect = locator.evaluate(
        "el => { const r = el.getBoundingClientRect(); return {left:r.left, top:r.top, right:r.right, bottom:r.bottom, width:r.width, height:r.height}; }"
    )
    return (
        rect["width"] > 0
        and rect["height"] > 0
        and rect["left"] >= -1
        and rect["top"] >= -1
        and rect["right"] <= width + 1
        and rect["bottom"] <= height + 1
    )


def check_stats(page, width: int):
    stats = page.locator(".dashboard-stats")
    if stats.count() == 0:
        return True, "no stat tiles"

    cards = stats.first.locator(":scope > *:visible")
    positions = cards.evaluate_all(
        "els => els.map(el => { const r=el.getBoundingClientRect(); return {top:r.top,left:r.left}; })"
    )
    if len(positions) < 2:
        return True, "fewer than two stat tiles"

    rows = []
    for item in sorted(positions, key=lambda p: (p["top"], p["left"])):
        existing = next((row for row in rows if abs(row[0]["top"] - item["top"]) <= 1), None)
        if existing is None:
            rows.append([item])
        else:
            existing.append(item)

    if len(rows) == 1:
        return True, "one row"
    if width <= 767 and len(positions) == 4 and len(rows) == 2 and all(len(row) == 2 for row in rows):
        return True, "four tiles in 2x2 mobile grid"
    return False, f"stat tiles form {len(rows)} rows ({[len(row) for row in rows]})"


def check_staff_modal(page, width: int, height: int):
    issues = []
    opener = page.locator("#openAddStaff")
    opener.click()
    modal = page.locator("#addStaffModal")
    modal.wait_for(state="visible")

    close_button = modal.locator(".modal-box-header .modal-close")
    if not within_viewport(close_button, width, height):
        issues.append("modal header close is outside the viewport")
    else:
        close_button.click()
        if modal.evaluate("el => el.classList.contains('active')"):
            issues.append("modal header close was not clickable")

    opener.click()
    modal.wait_for(state="visible")
    body = modal.locator(".modal-box-body")
    body.evaluate("el => { el.scrollTop = el.scrollHeight; }")
    time.sleep(0.1)

    cancel = modal.locator("#closeAddStaff")
    save = modal.locator("#saveAddStaff")
    if not within_viewport(cancel, width, height):
        issues.append("modal Cancel button is outside the viewport")
    if not within_viewport(save, width, height):
        issues.append("modal Add Staff button is outside the viewport")

    if within_viewport(cancel, width, height):
        cancel.click()
        if modal.evaluate("el => el.classList.contains('active')"):
            issues.append("modal Cancel button was not clickable")

    opener.click()
    modal.wait_for(state="visible")
    body.evaluate("el => { el.scrollTop = el.scrollHeight; }")
    time.sleep(0.1)
    save = modal.locator("#saveAddStaff")
    if within_viewport(save, width, height):
        save.click()  # Empty fields trigger client-side validation without a POST.
        if not modal.locator("#addErr").is_visible():
            issues.append("modal Add Staff button did not respond to a click")
    close_button = modal.locator(".modal-box-header .modal-close")
    if close_button.is_visible():
        close_button.click()

    return issues


def staff_modal_check() -> int:
    from playwright.sync_api import sync_playwright

    temp_dir = tempfile.TemporaryDirectory(prefix="doctor-staff-modal-")
    server = None
    try:
        temp_path = Path(temp_dir.name)
        user = prepare_django(temp_path / "ui-check.sqlite3", temp_path / "media")
        from django.conf import settings
        from django.test import Client
        from django.core.wsgi import get_wsgi_application

        settings.ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"]
        client = Client()
        client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        session_cookie = client.cookies[settings.SESSION_COOKIE_NAME].value
        server = make_server("127.0.0.1", 0, get_wsgi_application(), handler_class=QuietRequestHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base_url = f"http://127.0.0.1:{server.server_port}"
        chrome = next(
            (shutil.which(name) for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable") if shutil.which(name)),
            None,
        )
        if not chrome:
            raise RuntimeError("Could not find an installed Chromium/Chrome executable")

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=chrome, args=["--no-sandbox"])
            context = browser.new_context(viewport={"width": 320, "height": 528})
            context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": session_cookie, "domain": "127.0.0.1", "path": "/"}])
            page = context.new_page()
            page.goto(base_url + "/doctor/staff/", wait_until="networkidle", timeout=30000)
            hrefs = page.locator('link[rel="stylesheet"]').evaluate_all("els => els.map(el => el.href)")
            print("Stylesheets in rendered order:")
            for href in hrefs:
                print(f"  {href}")
            page.locator("#openAddStaff").click()
            modal = page.locator("#addStaffModal")
            modal.wait_for(state="visible")
            details = page.evaluate("""() => {
              const rect = el => { const r = el.getBoundingClientRect(); return {x:r.x,y:r.y,top:r.top,right:r.right,bottom:r.bottom,width:r.width,height:r.height}; };
              const box = document.querySelector('#addStaffModal .modal-box');
              const footer = document.querySelector('#addStaffModal .modal-box-footer');
              const submit = document.querySelector('#addStaffModal #saveAddStaff');
              return {box:rect(box), footer:rect(footer), submit:rect(submit), overflowY:getComputedStyle(document.querySelector('#addStaffModal .modal-box-body')).overflowY, viewportHeight:innerHeight, stylesheets:Array.from(document.querySelectorAll('link[rel="stylesheet"]')).map(l=>l.href)};
            }""")
            print(".modal-box rect:", details["box"])
            print(".modal-box-footer rect:", details["footer"])
            print('"Add Staff" button rect:', details["submit"])
            print(".modal-box-body overflowY:", details["overflowY"])
            print("Submit button inside viewport:", details["submit"]["bottom"] <= 528)
            SCREENSHOT_DIR.mkdir(exist_ok=True)
            page.screenshot(path=str(SCREENSHOT_DIR / "staff_modal_320.png"), full_page=True)
            passed = details["submit"]["bottom"] <= 528 and details["overflowY"] == "auto"
            browser.close()
            print("Modal check:", "PASS" if passed else "FAIL")
            return 0 if passed else 1
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        temp_dir.cleanup()


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("FAIL: Python Playwright is not installed. Install it in the active Python environment.")
        return 1

    SCREENSHOT_DIR.mkdir(exist_ok=True)
    results = []
    temp_dir = tempfile.TemporaryDirectory(prefix="doctor-ui-check-")
    temp_path = Path(temp_dir.name)
    server = None

    try:
        user = prepare_django(temp_path / "ui-check.sqlite3", temp_path / "media")
        from django.conf import settings
        from django.test import Client
        from django.core.wsgi import get_wsgi_application

        settings.ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"]
        test_client = Client()
        test_client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        session_cookie = test_client.cookies[settings.SESSION_COOKIE_NAME].value

        server = make_server("127.0.0.1", 0, get_wsgi_application(), handler_class=QuietRequestHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base_url = f"http://127.0.0.1:{server.server_port}"

        chrome = next(
            (shutil.which(name) for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable") if shutil.which(name)),
            None,
        )
        if not chrome:
            raise RuntimeError("Could not find an installed Chromium/Chrome executable")

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                executable_path=chrome,
                args=["--no-sandbox"],
            )
            context = browser.new_context(ignore_https_errors=True)
            context.add_cookies(
                [{"name": settings.SESSION_COOKIE_NAME, "value": session_cookie, "domain": "127.0.0.1", "path": "/"}]
            )
            page = context.new_page()
            current = {"console": [], "static": [], "page_errors": []}

            def on_console(message):
                if message.type == "error":
                    current["console"].append(message.text)

            def on_page_error(error):
                current["page_errors"].append(str(error))

            def is_static(url: str) -> bool:
                path = urlparse(url).path
                return path.startswith("/static/") or path.endswith((".css", ".js"))

            def on_request_failed(request):
                if is_static(request.url):
                    current["static"].append(f"{request.url}: {request.failure}")

            def on_response(response):
                if response.status >= 400 and is_static(response.url):
                    current["static"].append(f"HTTP {response.status}: {response.url}")

            page.on("console", on_console)
            page.on("pageerror", on_page_error)
            page.on("requestfailed", on_request_failed)
            page.on("response", on_response)

            for path in PAGES:
                slug = path.strip("/").replace("/", "_") or "home"
                for width, height in VIEWPORTS:
                    page.set_viewport_size({"width": width, "height": height})
                    current = {"console": [], "static": [], "page_errors": []}
                    checks = []
                    error = ""
                    try:
                        response = page.goto(base_url + path, wait_until="networkidle", timeout=30000)
                        if response is None:
                            checks.append((False, "navigation returned no response"))
                        elif response.status >= 400:
                            checks.append((False, f"page returned HTTP {response.status}"))
                        page.wait_for_timeout(150)

                        dimensions = page.evaluate(
                            "({width: window.innerWidth, scrollWidth: document.documentElement.scrollWidth})"
                        )
                        checks.append((dimensions["scrollWidth"] <= dimensions["width"] + 1, "horizontal overflow"))

                        stats_ok, stats_detail = check_stats(page, width)
                        checks.append((stats_ok, stats_detail))

                        headings = page.locator(".page-head h1, .page-head h2")
                        family_results = headings.evaluate_all(
                            "els => els.map(el => getComputedStyle(el).fontFamily.includes('Cormorant'))"
                        )
                        font_ok = all(family_results)
                        checks.append((font_ok, "page heading font family" if family_results else "no .page-head h1/h2"))

                        if path == "/doctor/staff/":
                            modal_issues = check_staff_modal(page, width, height)
                            checks.append((not modal_issues, "; ".join(modal_issues) or "staff modal controls"))

                        page.screenshot(path=str(SCREENSHOT_DIR / f"{slug}_{width}.png"), full_page=True)
                    except Exception as exc:  # Keep checking the remaining pages.
                        error = f"{type(exc).__name__}: {exc}"

                    if current["console"]:
                        checks.append((False, f"{len(current['console'])} console error(s)"))
                    if current["page_errors"]:
                        checks.append((False, f"{len(current['page_errors'])} page error(s)"))
                    if current["static"]:
                        checks.append((False, f"{len(current['static'])} failed static request(s)"))
                    if error:
                        checks.append((False, error))

                    passed = all(ok for ok, _ in checks)
                    details = "; ".join(detail for ok, detail in checks if not ok)
                    results.append((path, width, passed, details or "all checks passed"))

            browser.close()
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        temp_dir.cleanup()

    print(f"{'PAGE':42} {'WIDTH':>5} {'RESULT':>7}  DETAILS")
    print("-" * 110)
    for path, width, passed, details in results:
        print(f"{path:42} {width:5} {'PASS' if passed else 'FAIL':>7}  {details}")
    print(f"\nScreenshots: {SCREENSHOT_DIR}")
    failures = sum(not passed for _, _, passed, _ in results)
    print(f"Summary: {len(results) - failures} PASS, {failures} FAIL")
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--staff-modal", action="store_true", help="run the focused 320x528 staff modal check")
    args = parser.parse_args()
    if args.staff_modal:
        raise SystemExit(staff_modal_check())
    raise SystemExit(main())
