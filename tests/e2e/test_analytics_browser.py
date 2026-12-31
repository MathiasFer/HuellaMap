"""HM-51 browser end-to-end test of the Analytics dashboard, against a MOCKED backend.

The production build runs in Chromium (Vite preview on a dynamic port). Sessions are synthetic
oidc-client-ts users placed in sessionStorage with unsigned tokens, and
``/api/analytics/reports/dashboard`` plus the OIDC discovery document are answered by in-test
fakes. It exercises the real UI, routing, role gating, charts, privacy and data-quality states and
the PKCE step-up redirect, but it is not a real-backend or Keycloak integration test.

Usage (after ``npm run build`` in ``frontend``):
    python tests/e2e/test_analytics_browser.py
"""
import base64
import json
import re
import time
import urllib.parse

from playwright.sync_api import expect, sync_playwright

from test_search_browser import start_preview, stop


def token(claims):
    def encode(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")
    return f"{encode({'alg': 'none', 'typ': 'JWT'})}.{encode(claims)}.signature"


ORGANIZATION = token({"aud": ["reports-service", "analytics-service"], "realm_access": {"roles": ["ORGANIZATION"]}})
USER = token({"aud": ["reports-service", "analytics-service"], "realm_access": {"roles": ["USER"]}})
USER_WITHOUT_AUDIENCE = token({"aud": "reports-service", "realm_access": {"roles": ["USER"]}})
WITHOUT_ROLE = token({"aud": ["reports-service", "analytics-service"], "realm_access": {"roles": ["offline_access"]}})


def dashboard(**overrides):
    body = {
        "notice": "Las cifras describen los reportes registrados en HuellaMap. No son estadísticas oficiales.",
        "filters": {"from": "2026-10-01", "to": "2026-12-31", "timeZone": "America/Guayaquil"},
        "generatedAt": "2026-12-12T10:00:00Z",
        "privacy": {"suppressed": False, "minimumGroupSize": 5, "withheldValues": 2},
        "dataStatus": {"complete": True, "historyFromBeginning": True, "currentIntegrity": True,
                       "openQuarantine": 0, "minimalDataReports": 0, "warnings": []},
        "data": {
            "summary": {
                "totalReports": 128,
                "status": {"active": 60, "expiredWithoutClosure": 30, "validityUnknown": None, "closed": 38},
                "closuresByReason": {"REUNITED": 21, "ADOPTED": 9, "EXPIRED": 8},
                "removedByModeration": 6,
                "declaredResolution": {"count": 30, "rate": 0.234375},
                "resolutionTime": {"sampleSize": 27, "resolutionsWithoutTime": 3, "minimumSample": 10,
                                   "medianHours": 52.5, "p90Hours": 300},
            },
            "distributions": [
                {"dimension": "TYPE", "total": 128, "buckets": [
                    {"key": "LOST", "count": 70, "percentage": 54.7},
                    {"key": "FOUND", "count": 40, "percentage": 31.3},
                    {"key": "SIGHTED", "count": 18, "percentage": 14.1}]},
                {"dimension": "LOCALITY", "total": 128, "buckets": [
                    {"key": "Quito", "count": 100, "percentage": 78.1},
                    {"key": "Cumbayá", "count": None, "percentage": None},
                    {"key": "OTHER_LOCALITIES", "count": 25, "percentage": 19.5}]},
            ],
            "trend": {"granularity": "MONTH", "resolutionsWithoutTime": 3, "points": [
                {"periodStart": "2026-10-01", "created": 40, "declaredResolutions": 8},
                {"periodStart": "2026-11-01", "created": 44, "declaredResolutions": None},
                {"periodStart": "2026-12-01", "created": 44, "declaredResolutions": 12}]},
        },
    }
    body.update(overrides)
    return body


def new_page(browser, frontend, access_token, responder, requests):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="es-EC")
    authority = f"{frontend}/auth/realms/huellamap"
    if access_token:
        user = {
            "access_token": access_token, "token_type": "Bearer", "scope": "openid profile email reports-service-audience",
            "profile": {"sub": "synthetic-user", "name": "Persona de prueba"},
            "expires_at": int(time.time()) + 3600,
        }
        context.add_init_script(
            f"sessionStorage.setItem({json.dumps(f'oidc.user:{authority}:huellamap-web')}, {json.dumps(json.dumps(user))})")
    page = context.new_page()
    page.route(re.compile(r"https://tile\.openstreetmap\.org/.*"), lambda route: route.abort())
    page.route(re.compile(r".*/auth/realms/huellamap/\.well-known/openid-configuration$"), lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps({
            "issuer": authority,
            "authorization_endpoint": f"{authority}/protocol/openid-connect/auth",
            "token_endpoint": f"{authority}/protocol/openid-connect/token",
            "end_session_endpoint": f"{authority}/protocol/openid-connect/logout",
            "jwks_uri": f"{authority}/protocol/openid-connect/certs",
        })))

    def analytics(route):
        requests.append({
            "query": urllib.parse.parse_qs(urllib.parse.urlparse(route.request.url).query),
            "authorization": route.request.headers.get("authorization"),
        })
        status, body = responder(route.request)
        route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

    page.route(re.compile(r".*/api/analytics/reports/dashboard\?.*"), analytics)
    return context, page


def run():
    process, frontend = start_preview()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)

            # Anonymous visitors are sent to login.
            requests = []
            context, page = new_page(browser, frontend, None, lambda request: (200, dashboard()), requests)
            page.goto(frontend + "/analytics")
            expect(page).to_have_url(re.compile(r"/login$|/auth/realms/huellamap/protocol/openid-connect/auth"))
            assert not requests
            context.close()
            print("PASS unauthenticated redirect to login")

            # An account without a role sees access denied and no navigation entry; the service is not called.
            requests = []
            context, page = new_page(browser, frontend, WITHOUT_ROLE, lambda request: (200, dashboard()), requests)
            page.goto(frontend + "/analytics")
            expect(page.get_by_text("No tienes acceso a las estadísticas de reportes.")).to_be_visible()
            expect(page.get_by_role("link", name="Estadísticas")).to_have_count(0)
            assert not requests
            context.close()
            print("PASS access denied without a role")

            # A USER opens the dashboard from the navigation.
            requests = []
            context, page = new_page(browser, frontend, USER, lambda request: (200, dashboard()), requests)
            page.goto(frontend + "/reports")
            page.get_by_role("link", name="Estadísticas").click()
            expect(page.locator(".stat-value").first).to_have_text("128")
            assert requests[-1]["authorization"] == f"Bearer {USER}"
            context.close()
            print("PASS dashboard for USER")

            # ORGANIZATION: navigation, charts, withheld values, filters through the URL.
            requests = []
            context, page = new_page(browser, frontend, ORGANIZATION, lambda request: (200, dashboard()), requests)
            page.goto(frontend + "/reports")
            page.get_by_role("link", name="Estadísticas").click()
            expect(page.get_by_text("Del 1 de octubre de 2026 al 31 de diciembre de 2026")).to_be_visible()
            expect(page.locator(".stat-value").first).to_have_text("128")
            # Created is one line; resolutions are two isolated points around the withheld month.
            expect(page.locator(".trend-chart svg polyline")).to_have_count(1)
            expect(page.locator(".trend-chart .trend-resolved .trend-marker")).to_have_count(2)
            row = page.locator(".bar-table tr", has=page.get_by_role("rowheader", name="Cumbayá"))
            expect(row.locator(".bar")).to_have_count(0)
            expect(row.locator(".bar-value").first).to_have_text("Reservado")
            assert requests[-1]["authorization"] == f"Bearer {ORGANIZATION}"
            hit = page.locator(".chart-hit").nth(1)
            hit.hover()
            expect(page.locator(".chart-tooltip")).to_contain_text("Resoluciones: Reservado")
            print("PASS authorized dashboard, charts and withheld values")

            page.get_by_label("Desde (mes)").fill("2026-02")
            page.get_by_label("Hasta (mes)").fill("2026-03")
            page.get_by_label("Agrupar por").select_option("DAY")
            page.get_by_label("Especie").select_option("CAT")
            page.get_by_role("button", name="Aplicar").click()
            expect(page).to_have_url(re.compile(r"/analytics\?from=2026-02&to=2026-03&granularity=DAY&species=CAT$"))
            page.wait_for_function("() => document.querySelector('.analytics-range')")
            last = requests[-1]["query"]
            assert last == {"granularity": ["DAY"], "from": ["2026-02-01"], "to": ["2026-03-31"], "species": ["CAT"]}, last
            print("PASS whole-month filters")

            page.set_viewport_size({"width": 360, "height": 800})
            page.reload()
            expect(page.locator(".stat-value").first).to_be_visible()
            overflow = page.evaluate("""() => ({
              viewport: window.innerWidth,
              document: document.documentElement.scrollWidth,
              elements: [...document.querySelectorAll('body *')].filter(element => {
                const bounds = element.getBoundingClientRect()
                return bounds.width && bounds.right > window.innerWidth && element instanceof HTMLElement
              }).slice(0, 10).map(element => element.tagName + '.' + element.className)
            })""")
            assert overflow["document"] <= overflow["viewport"], overflow
            context.close()
            print("PASS 360 px layout")

            # Suppression and incomplete coverage.
            requests = []
            context, page = new_page(browser, frontend, ORGANIZATION, lambda request: (200, dashboard(
                privacy={"suppressed": True, "minimumGroupSize": 5, "withheldValues": 0}, data=None,
                dataStatus={"complete": False, "historyFromBeginning": False, "currentIntegrity": False,
                            "openQuarantine": 2, "minimalDataReports": 0, "warnings": []})), requests)
            page.goto(frontend + "/analytics?locality=Pifo")
            expect(page.get_by_text("No mostramos cifras para esta selección.")).to_be_visible()
            expect(page.get_by_role("heading", name="Datos incompletos")).to_be_visible()
            expect(page.get_by_text(re.compile("Hay 2 eventos en cuarentena"))).to_be_visible()
            expect(page.locator(".stat-value")).to_have_count(0)
            expect(page.locator(".trend-chart")).to_have_count(0)
            context.close()
            print("PASS suppression and incomplete data")

            # Service unavailable, then retry.
            attempts = {"count": 0}

            def flaky(request):
                attempts["count"] += 1
                return (503, {}) if attempts["count"] == 1 else (200, dashboard())

            context, page = new_page(browser, frontend, ORGANIZATION, flaky, [])
            page.goto(frontend + "/analytics")
            expect(page.get_by_text(re.compile("no está disponible"))).to_be_visible()
            page.get_by_role("button", name="Reintentar").click()
            expect(page.locator(".stat-value").first).to_have_text("128")
            context.close()
            print("PASS unavailable and retry")

            # A token without the analytics audience triggers a fresh PKCE request for the optional scope.
            context, page = new_page(browser, frontend, USER_WITHOUT_AUDIENCE, lambda request: (401, {}), [])
            authorize = []
            page.route(re.compile(r".*/protocol/openid-connect/auth\?.*"), lambda route: (
                authorize.append(route.request.url), route.fulfill(status=200, body="redirected")))
            page.goto(frontend + "/analytics?granularity=MONTH")
            page.get_by_role("button", name="Confirmar acceso").click()
            page.wait_for_function("() => document.body.textContent.includes('redirected')")
            params = urllib.parse.parse_qs(urllib.parse.urlparse(authorize[-1]).query)
            assert params["scope"] == ["openid profile email reports-service-audience analytics-service-audience"], params["scope"]
            assert params["code_challenge_method"] == ["S256"] and params["code_challenge"][0]
            assert params["response_type"] == ["code"] and params["client_id"] == ["huellamap-web"]
            context.close()
            print("PASS PKCE step-up with the analytics audience scope")

            browser.close()
    finally:
        stop(process)
    print("PASS: HM-51 analytics browser E2E (mocked backend)")


if __name__ == "__main__":
    run()
