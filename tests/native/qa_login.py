"""HM-38 helper: completes a real Keycloak sign-in started by a native HuellaMap app.

The app builds the Authorization Code + PKCE request and keeps the verifier; this helper only
plays the system browser. It opens the captured authorization URL in a host Chromium, submits
the QA account on the Keycloak form and returns the redirect (code and state) without following
it, so the test delivers it the way the operating system would: an Android intent for the
custom scheme, or a request to the Windows loopback listener. TLS verification stays on.

The account comes from QA_NATIVE_USERNAME / QA_NATIVE_PASSWORD, or else from
QA_E2E_USER_A_USERNAME / QA_E2E_USER_A_PASSWORD; a USER role account is enough.
"""
import os
import time
import urllib.parse


def qa_account():
    username = os.environ.get("QA_NATIVE_USERNAME") or os.environ.get("QA_E2E_USER_A_USERNAME", "")
    password = os.environ.get("QA_NATIVE_PASSWORD") or os.environ.get("QA_E2E_USER_A_PASSWORD", "")
    if not username or not password:
        raise AssertionError("--real-login needs QA_NATIVE_USERNAME/PASSWORD or QA_E2E_USER_A_USERNAME/PASSWORD.")
    return username, password


def keycloak_redirect(authorization_url, redirect_uri, username, password, timeout=60):
    from playwright.sync_api import sync_playwright

    if urllib.parse.urlsplit(authorization_url).scheme != "https":
        raise AssertionError("The authorization URL is not HTTPS.")
    captured = {}

    def authenticate(route):
        response = route.fetch(max_redirects=0)
        captured["location"] = response.headers.get("location", "")
        captured["status"] = response.status
        route.fulfill(status=200, content_type="text/plain", body="HM-38: redirect captured for the app.")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_context().new_page()
            page.route(lambda url: "/login-actions/authenticate" in url, authenticate)
            page.goto(authorization_url, wait_until="domcontentloaded")
            page.locator("#username").fill(username)
            page.locator("#password").fill(password)
            page.locator("#kc-login").click()
            deadline = time.monotonic() + timeout
            while "status" not in captured and time.monotonic() < deadline:
                page.wait_for_timeout(250)
        finally:
            browser.close()

    location = captured.get("location", "")
    if not location.startswith(redirect_uri + "?"):
        raise AssertionError(
            f"Keycloak did not redirect to {redirect_uri} (HTTP {captured.get('status')}); "
            "check the account, its required actions and the client's redirect URIs.")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)
    if "error" in query or not query.get("code") or not query.get("state"):
        raise AssertionError(f"Keycloak returned no authorization code: {sorted(query)}")
    return location
