"""Exercise real browser refresh rotation and session loss in the default local stack."""
import json
import re
import uuid
from urllib.parse import parse_qs, urlencode

from playwright.sync_api import expect, sync_playwright

import test_report_photos_browser as photos

TOKEN_URL = photos.ISSUER + "/protocol/openid-connect/token"
LOGOUT_URL = photos.ISSUER + "/protocol/openid-connect/logout"


def browser_session(page):
    return page.evaluate("""() => {
        const key = Object.keys(sessionStorage).find(value => value.startsWith('oidc.user:'));
        return key ? JSON.parse(sessionStorage.getItem(key)) : null;
    }""")


def protocol_post(url, **fields):
    return photos.reports_e2e.request(url, method="POST", body=urlencode(
        dict(fields, client_id="huellamap-web")
    ).encode(), content_type="application/x-www-form-urlencoded")


def expect_revoked(refresh):
    status, body, _ = protocol_post(TOKEN_URL, grant_type="refresh_token", refresh_token=refresh)
    assert status == 400 and json.loads(body).get("error") == "invalid_grant"


def run():
    account, _ = photos.provision_accounts()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        refresh_statuses = []
        issued_lifetimes = []
        fixture = None
        cleanup_token = None

        def track_exchange(route):
            # Speed up only the browser timer, while exchanging real rotating Keycloak tokens.
            body = parse_qs(route.request.post_data or "")
            grant = body.get("grant_type", [""])[0]
            response = route.fetch()
            if grant == "authorization_code" and response.ok:
                result = response.json()
                claims = json.loads(photos.reports_e2e.oidc.decode_part(result["access_token"].split(".")[1]))
                issued_lifetimes.append(claims["exp"] - claims["iat"])
                result["expires_in"] = 14
                route.fulfill(response=response, json=result)
            else:
                if grant == "refresh_token":
                    refresh_statuses.append(response.status)
                route.fulfill(response=response)

        page.route(TOKEN_URL, track_exchange)
        try:
            photos.login(page, account)
            original = browser_session(page)
            assert original and original.get("refresh_token")
            assert issued_lifetimes == [300], "Browser access JWT lifetime differs from realm policy"
            page.get_by_role("link", name="Mis reportes").click()
            fixture = photos.create_report(page, "HM32 session regression " + uuid.uuid4().hex[:10], True)
            cleanup_token = browser_session(page)["access_token"]

            page.wait_for_function("""() => {
                const key = Object.keys(sessionStorage).find(value => value.startsWith('oidc.user:'));
                const stored = key ? JSON.parse(sessionStorage.getItem(key)) : null;
                return stored && stored.expires_at - Date.now() / 1000 > 60;
            }""", timeout=20_000)
            renewed = browser_session(page)
            assert refresh_statuses == [200], "Expected one automatic refresh exchange"
            assert renewed["refresh_token"] != original["refresh_token"], "Refresh token was not rotated"
            assert renewed["access_token"] != original["access_token"], "Access token was not renewed"
            assert page.evaluate("Object.keys(localStorage).every(key => !key.startsWith('oidc.'))")
            account_page = context.new_page()
            account_page.goto(page.get_by_role("link", name="Mi cuenta").get_attribute("href"))
            expect(account_page.locator("html")).to_have_attribute("lang", "es")
            account_page.wait_for_function("""() => {
                const environment = document.querySelector('#environment');
                return !!environment && JSON.parse(environment.textContent).locale === 'es';
            }""")
            account_page.close()
            # Keycloak replay detection can invalidate the session. Check logout on this session first.
            page.get_by_role("button", name="Salir").click()
            expect(page.get_by_role("link", name="Iniciar sesión")).to_be_visible(timeout=20_000)
            expect_revoked(renewed["refresh_token"])
            page.goto(photos.FRONTEND + "/dashboard")
            page.wait_for_url(re.compile(r"/login"))
            expect(page.get_by_role("link", name="Mi cuenta")).to_have_count(0)

            photos.login(page, account)
            expect(page.get_by_role("link", name="Mi cuenta")).to_have_attribute(
                "href", photos.ISSUER + "/account/"
            )
            current = browser_session(page)
            assert protocol_post(LOGOUT_URL, refresh_token=current["refresh_token"])[0] in (200, 204)
            public_path = photos.FRONTEND + "/reports/" + fixture["id"]
            page.goto(public_path)
            expect(page.locator(".detail-card h1")).to_be_visible()
            expect(page.get_by_role("link", name="Iniciar sesión")).to_be_visible(timeout=20_000)
            expect(page.get_by_role("link", name="Mi cuenta")).to_have_count(0)
            expect(page.locator(".detail-card h1")).to_be_visible()
            assert browser_session(page) is None, "Rejected refresh was retained in session storage"
            assert refresh_statuses == [200, 400], "Session loss caused duplicate or looping refresh"
            page.reload()
            expect(page.locator(".detail-card h1")).to_be_visible()
            assert refresh_statuses == [200, 400], "Anonymous report read unexpectedly attempted renewal"
        finally:
            if fixture and cleanup_token:
                photos.reports_e2e.request(
                    "http://127.0.0.1:8282/api/reports/" + fixture["id"] + "/close",
                    method="POST", token=cleanup_token, body=b'{"reason":"EXPIRED"}',
                    content_type="application/json",
                )
            browser.close()
    print("PASS: browser login, automatic rotation, logout, protected route, and public report after session loss")


if __name__ == "__main__":
    run()
