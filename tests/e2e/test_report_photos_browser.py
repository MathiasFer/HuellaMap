"""Run against root Docker Compose with Playwright and Chromium installed."""
import json
import os
import shutil
import tempfile
import threading
import uuid
from http.server import HTTPServer
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import expect, sync_playwright

# The disposable test users are provisioned using the existing local PKCE flow.
os.environ.setdefault("IDENTITY_CLIENT_ID", "huellamap-desktop")
os.environ.setdefault("IDENTITY_REDIRECT_URI", "http://127.0.0.1:49152/oauth/callback")

import test_reports_api_e2e as reports_e2e

FRONTEND = "http://localhost:5173"
ISSUER = "http://127.0.0.1:8181/auth/realms/huellamap"
CONSENT = "Autorizo que la fotografía sea visible públicamente en HuellaMap."


def provision_accounts():
    status, body, _ = reports_e2e.request(ISSUER + "/.well-known/openid-configuration")
    assert status == 200
    discovery = json.loads(body)
    callback = HTTPServer(("127.0.0.1", 49152), reports_e2e.oidc.CallbackHandler)
    thread = threading.Thread(target=callback.serve_forever, daemon=True)
    thread.start()
    accounts = reports_e2e.get_test_accounts(True)
    try:
        with tempfile.TemporaryDirectory() as folder:
            for index, (username, password, email) in enumerate(accounts):
                reports_e2e.authenticate(
                    discovery, ISSUER, username, password, email, Path(folder) / str(index)
                )
    finally:
        callback.shutdown()
        callback.server_close()
        thread.join(timeout=5)
    return accounts


def login(page, account):
    username, password, _ = account
    page.goto(FRONTEND)
    page.get_by_role("link", name="Iniciar sesión").click()
    page.locator("#username").fill(username)
    page.locator("#password").fill(password)
    page.locator("#kc-login").click()
    expect(page.get_by_role("link", name="Mis reportes")).to_be_visible(timeout=20_000)


def create_report(page, marker, consent):
    page.get_by_role("button", name="+ Nuevo reporte").click()
    form = page.locator("form.editor-card")
    checkbox = form.get_by_label(CONSENT)
    expect(checkbox).not_to_be_checked()
    expect(checkbox).to_be_disabled()
    upload = {"name": "report-photo.png", "mimeType": "image/png", "buffer": reports_e2e.one_pixel_png()}
    form.locator("input[type=file]").set_input_files(upload)
    expect(checkbox).to_be_enabled()
    expect(checkbox).not_to_be_checked()
    if consent:
        checkbox.check()
        form.get_by_role("button", name="Quitar fotografía").click()
        expect(checkbox).not_to_be_checked()
        expect(checkbox).to_be_disabled()
        form.locator("input[type=file]").set_input_files(upload)
        checkbox.check()
    submit = form.get_by_role("button", name="Publicar reporte")
    expect(submit).to_be_enabled(timeout=20_000)
    form.locator("select").nth(0).select_option("LOST")
    form.locator("select").nth(1).select_option("DOG")
    form.get_by_label("Tamaño").fill("Mediano")
    form.get_by_label("Edad aproximada").fill("Adulto")
    form.get_by_label("Colores (separados por coma)").fill("café")
    form.get_by_label("Descripción").fill(marker)
    with page.expect_response(lambda response: response.url.endswith("/api/reports")
                              and response.request.method == "POST") as result:
        submit.click()
    assert result.value.status == 201, "Browser report creation failed"
    expect(page.get_by_text("Tu reporte se publicó correctamente.")).to_be_visible()
    return result.value.json()


def authenticated_status(page, path, close=False):
    return page.evaluate(
        """async ({path, close}) => {
          const key = Object.keys(sessionStorage).find(key => key.startsWith('oidc.user:'));
          const user = JSON.parse(sessionStorage.getItem(key));
          const headers = { Authorization: 'Bearer ' + user.access_token };
          if (close) headers['Content-Type'] = 'application/json';
          const response = await fetch(path, {
            headers, method: close ? 'POST' : 'GET',
            body: close ? JSON.stringify({reason: 'EXPIRED'}) : undefined,
          });
          return response.status;
        }""", {"path": path, "close": close}
    )


def image_path(report):
    return f"/api/reports/{report['id']}/images/{report['images'][0]['id']}"


def assert_photo(page, selector):
    # Wait on a boolean rather than emitting the signed URL in a failed locator assertion.
    page.wait_for_function(
        "(selector) => { const img = document.querySelector(selector); return !!img?.naturalWidth; }",
        arg=selector,
    )


def wait_until_listed(page, report_id, marker):
    """The listing comes from Search, which receives a new report a few seconds after Reports saves it."""
    query = urlencode({"q": marker, "page": 0, "size": 20})
    for _ in range(60):
        response = page.request.get(f"{FRONTEND}/api/search/reports?{query}")
        if response.ok and any(item["id"] == report_id for item in response.json()["items"]):
            return
        page.wait_for_timeout(500)
    raise AssertionError("The new report did not reach Search in 30 seconds.")


def assert_no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def run():
    if not shutil.which("openssl"):
        raise SystemExit("OpenSSL is required on PATH for local OIDC test account provisioning.")
    owner_account, visitor_account = provision_accounts()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        owner = browser.new_page(viewport={"width": 1280, "height": 800})
        visitor = browser.new_page(viewport={"width": 1280, "height": 800})
        anonymous = browser.new_page(viewport={"width": 1280, "height": 800})
        storage_requests = []
        page_errors = []
        for page in (owner, visitor, anonymous):
            def check_storage(request):
                target = urlsplit(request.url)
                if target.hostname == "127.0.0.1" and target.port == 8333:
                    storage_requests.append("authorization" in request.all_headers())
            page.on("request", check_storage)
            page.on("pageerror", lambda _: page_errors.append(True))

        fixtures = []
        closed = set()
        try:
            login(owner, owner_account)
            owner.get_by_role("link", name="Mis reportes").click()
            marker = "HM29 browser regression " + uuid.uuid4().hex[:10]
            private = create_report(owner, marker + " private", False)
            fixtures.append(private)
            public = create_report(owner, marker + " public", True)
            fixtures.append(public)
            private_card = owner.locator("article.report-card", has_text=marker + " private")
            private_card.scroll_into_view_if_needed()
            expect(private_card.get_by_text("Foto privada")).to_be_visible()
            owner.wait_for_function("() => [...document.images].some(img => img.src.startsWith('blob:') && img.naturalWidth > 0)")
            assert anonymous.request.get(FRONTEND + image_path(private) + "/public-url").status == 404

            wait_until_listed(anonymous, public["id"], marker)
            for width in (1280, 360):
                anonymous.set_viewport_size({"width": width, "height": 800})
                anonymous.goto(FRONTEND + "/reports")
                card = anonymous.locator("article.report-card", has_text=marker + " public")
                expect(card).to_be_visible()
                card.scroll_into_view_if_needed()
                anonymous.wait_for_function(
                    """marker => [...document.querySelectorAll('article.report-card')]
                      .find(card => card.textContent.includes(marker))
                      ?.querySelector('img.report-photo-img')?.naturalWidth > 0""",
                    arg=marker + " public",
                )
                assert_no_overflow(anonymous)
                anonymous.goto(FRONTEND + "/reports/" + public["id"])
                assert_photo(anonymous, ".detail-photo-frame img.report-photo-img")
                assert_no_overflow(anonymous)
                expect(anonymous.get_by_role("button", name="Editar", exact=True)).to_have_count(0)
                expect(anonymous.get_by_role("button", name="Cerrar", exact=True)).to_have_count(0)
            assert anonymous.evaluate(
                """() => [...Object.values(localStorage), ...Object.values(sessionStorage)]
                  .every(value => !value.includes('X-Amz-Signature'))"""
            ), "Signed URL persisted in browser storage"
            anonymous.goto(FRONTEND + "/reports/" + private["id"])
            expect(anonymous.locator(".detail-photo-fallback")).to_be_visible()
            expect(anonymous.locator(".detail-photo-frame img")).to_have_count(0)

            login(visitor, visitor_account)
            assert authenticated_status(visitor, image_path(private)) == 403
            detail = FRONTEND + "/reports/" + public["id"]
            detail_api = FRONTEND + "/api/reports/" + public["id"]
            attempts = []

            def reject_bearer_once(route):
                headers = route.request.all_headers()
                attempts.append("authorization" in headers)
                if "authorization" in headers:
                    headers["authorization"] = "Bearer intentionally-invalid-test-token"
                route.continue_(headers=headers)

            visitor.route(detail_api, reject_bearer_once)
            visitor.goto(detail)
            assert_photo(visitor, ".detail-photo-frame img.report-photo-img")
            visitor.unroute(detail_api, reject_bearer_once)
            assert attempts == [True, False], f"Expected one anonymous retry after rejected bearer, got {attempts}"
            expect(visitor.get_by_role("button", name="Editar", exact=True)).to_have_count(0)
            expect(visitor.get_by_role("button", name="Cerrar", exact=True)).to_have_count(0)

            assert authenticated_status(owner, "/api/reports/" + public["id"] + "/close", close=True) == 200
            closed.add(public["id"])
            assert anonymous.request.get(FRONTEND + image_path(public) + "/public-url").status == 404
            assert storage_requests and not any(storage_requests), "Storage received an Authorization header"
            assert not page_errors, "Unexpected browser JavaScript error"
        finally:
            for report in fixtures:
                if report["id"] not in closed:
                    authenticated_status(owner, "/api/reports/" + report["id"] + "/close", close=True)
            browser.close()
    print("PASS: Chromium OIDC, photo consent, public cards/details, private access, 401 fallback, closure, and 1280/360 layouts")


if __name__ == "__main__":
    run()
