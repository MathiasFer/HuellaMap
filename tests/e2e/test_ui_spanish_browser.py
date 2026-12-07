"""Capture HM-31 Spanish UI screenshots and verify 360/1280 layouts."""
import json
import re
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

import test_report_photos_browser as photos

FRONTEND = photos.FRONTEND
SHOTS = Path(__file__).resolve().parents[2] / "artifacts" / "hm31"
VIEWPORTS = (1280, 360)


def assert_no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def capture(page, name):
    for width in VIEWPORTS:
        page.set_viewport_size({"width": width, "height": 800})
        page.wait_for_timeout(150)
        assert_no_overflow(page)
        page.screenshot(path=str(SHOTS / f"{name}-{width}.png"), full_page=True)


def open_login(page):
    page.goto(FRONTEND + "/reports")
    page.get_by_role("link", name="Iniciar sesión").click()
    page.wait_for_url(re.compile(r"/realms/huellamap/protocol/openid-connect/auth"))
    expect(page.locator("html")).to_have_attribute("lang", "es")
    expect(page.locator("#kc-login")).to_contain_text("Iniciar sesión")


def public_report_id():
    with urllib.request.urlopen(FRONTEND + "/api/reports?page=0&size=1") as response:
        reports = json.load(response)
    assert reports, "At least one public report is required for the screenshot regression."
    return reports[0]["id"]


def run():
    SHOTS.mkdir(parents=True, exist_ok=True)
    owner_account, _ = photos.provision_accounts()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)

        public = browser.new_page(viewport={"width": 1280, "height": 800})
        public.goto(FRONTEND + "/")
        expect(public.locator(".hero h1")).to_be_visible()
        capture(public, "01-landing")

        public.goto(FRONTEND + "/reports")
        expect(public.locator("article.report-card").first).to_be_visible()
        capture(public, "02-reports")

        public.goto(FRONTEND + f"/reports/{public_report_id()}")
        expect(public.locator(".detail-card h1")).to_be_visible()
        capture(public, "03-report-detail")

        owner_context = browser.new_context(viewport={"width": 1280, "height": 800})
        owner = owner_context.new_page()
        photos.login(owner, owner_account)
        owner.goto(FRONTEND + "/dashboard")
        expect(owner.get_by_role("heading", name="Mis reportes")).to_be_visible()
        capture(owner, "04-dashboard")

        account_link = owner.get_by_role("link", name="Mi cuenta")
        expect(account_link).to_have_attribute("href", re.compile(r"/realms/huellamap/account/$"))
        account = owner_context.new_page()
        account.goto(account_link.get_attribute("href"))
        expect(account.locator("html")).to_have_attribute("lang", "es")
        account.wait_for_function("""() => {
            const environment = document.querySelector('#environment');
            return !!environment && JSON.parse(environment.textContent).locale === 'es';
        }""")
        account.close()

        owner.get_by_role("button", name="+ Nuevo reporte").click()
        form = owner.locator("form.editor-card")
        expect(form).to_be_visible()
        form.get_by_role("button", name="Publicar reporte").click()
        expect(form.locator(".message-error")).to_have_text("Ingresa el tamaño de la mascota.")
        capture(owner, "05-report-form-validation")

        login = browser.new_page(viewport={"width": 1280, "height": 800})
        open_login(login)
        capture(login, "06-login")
        login.get_by_role("link", name="Registrarse").click()
        login.wait_for_url(re.compile(r"/login-actions/registration"))
        expect(login.locator("html")).to_have_attribute("lang", "es")
        expect(login.locator("#kc-page-title")).to_contain_text(re.compile("Registr", re.IGNORECASE))
        capture(login, "07-register")

        reset = browser.new_page(viewport={"width": 1280, "height": 800})
        open_login(reset)
        reset.get_by_role("link", name=re.compile("olvidado", re.IGNORECASE)).click()
        reset.wait_for_url(re.compile(r"/login-actions/reset-credentials"))
        expect(reset.locator("html")).to_have_attribute("lang", "es")
        expect(reset.locator("#kc-page-title")).to_contain_text(re.compile("contrase", re.IGNORECASE))
        capture(reset, "08-password-reset")

        browser.close()
    print("PASS: Spanish login/registration/password reset and app screenshots at 1280/360")


if __name__ == "__main__":
    run()
