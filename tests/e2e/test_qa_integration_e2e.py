#!/usr/bin/env python3
"""HM-38 live QA integration: Search, Analytics, event propagation and their web UI.

Runs only against deployed HTTPS services; nothing is mocked. It complements
test_reports_api_e2e.py, which already covers sign-in, roles, the Reports lifecycle, ownership
and logout, and is meant to run right after it in the same End-to-End (E2E) Tests job.

Each run creates five reports with a unique locality (Analytics publishes no cohort smaller than
its minimum group size of five), then checks:

* Search is public and indexes exactly those five reports (Reports outbox -> Kafka -> Search);
* two updates of one report leave one document with the newest version;
* Analytics answers 401 without a token and the same figures to a USER and to an ORGANIZATION user,
  and counts exactly five reports, also after twelve events for them (versions and redelivery
  must not inflate any figure), with no new quarantined event;
* closing the reports removes them from Search and Analytics counts them as closed;
* the deployed web app shows the five results on /reports and the total on /analytics.

A missing account, scope, route or an Analytics answer withheld for privacy fails the run: it
never passes by skipping. n8n delivery is not observable from outside the private network; the
run prints the report IDs and time window to check the automation receipts (see
docs/hm-38-qa-integration-validation.md).

Environment:
    E2E_API_BASE_URL               QA origin (default https://qa.huellamap.dynv6.net)
    IDENTITY_ISSUER                QA realm issuer
    QA_SEARCH_API_BASE_URL         Search base URL if not served by the QA origin (optional)
    QA_ANALYTICS_API_BASE_URL      Analytics base URL if not served by the QA origin (optional)
    QA_E2E_USER_A_USERNAME/PASSWORD, QA_E2E_USER_B_USERNAME/PASSWORD   USER role accounts
    QA_E2E_ORG_USERNAME/PASSWORD   ORGANIZATION role account (not ADMIN)
"""

import calendar
import datetime
import http.server
import json
import os
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import test_reports_api_e2e as reports_e2e  # noqa: E402  (also loads the OIDC helpers)

oidc = reports_e2e.oidc
COHORT = 5  # Analytics' minimum group size: smaller cohorts are never published.
ANALYTICS_SCOPE = os.environ.get("QA_ANALYTICS_OIDC_SCOPE", "analytics-service-audience")
PROPAGATION_SECONDS = int(os.environ.get("QA_PROPAGATION_TIMEOUT_SECONDS", "180"))


def env(name):
    value = os.environ.get(name, "")
    if not value:
        raise AssertionError(f"{name} is required for the HM-38 live integration run.")
    return value


def https_base(name, default):
    value = (os.environ.get(name) or default).rstrip("/")
    if urllib.parse.urlsplit(value).scheme != "https":
        raise AssertionError(f"{name} must be an HTTPS URL; live checks never use plain HTTP.")
    return value


def eventually(check, description, timeout=PROPAGATION_SECONDS, interval=5):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        result, last = check()
        if result:
            return last
        time.sleep(interval)
    raise AssertionError(f"Timed out after {timeout}s waiting for {description}. Last observation: {last}")


def current_month():
    """Calendar month in Ecuador time (the Analytics zone); refuses to straddle a month edge."""
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-5)))
    last_day = calendar.monthrange(now.year, now.month)[1]
    if now.day == last_day and now.hour >= 22 or now.day == 1 and now.hour < 1:
        raise AssertionError("Run outside the first and last hour of the month so the cohort stays in one month.")
    return now.date().replace(day=1), now.date().replace(day=last_day)


def create_report(api_base, token, nonce, locality):
    valid_until = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2))
    report = {
        "type": "SIGHTED",
        "species": "DOG",
        "sex": "UNKNOWN",
        "size": "Medium",
        "ageRange": "Adult",
        "colors": ["brown"],
        "description": f"Automated HM-38 QA integration report {nonce}; not a real animal report.",
        "validUntil": valid_until.isoformat().replace("+00:00", "Z"),
        "locality": locality,
    }
    boundary = "----HuellaMapHM38" + secrets.token_hex(16)
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="report"; filename="report.json"\r\n'
        "Content-Type: application/json\r\n\r\n"
    ).encode("ascii") + json.dumps(report).encode("utf-8") + f"\r\n--{boundary}--\r\n".encode("ascii")
    status, content, _ = reports_e2e.request(
        api_base + "/api/reports", "POST", token, body, f"multipart/form-data; boundary={boundary}")
    reports_e2e.assert_status(status, 201, "Create HM-38 report", content)
    return json.loads(content)["id"]


def search(search_base, query):
    url = search_base + "/api/search/reports?" + urllib.parse.urlencode({"q": query, "page": 0, "size": 50})
    status, page = reports_e2e.json_request(url)  # no Authorization header: Search is public
    reports_e2e.assert_status(status, 200, "Public Search request")
    if not isinstance(page, dict) or not isinstance(page.get("items"), list):
        raise AssertionError("Search did not answer with its JSON page (is the route deployed?).")
    return page


def summary(analytics_base, token, month, locality):
    query = urllib.parse.urlencode({"from": month[0].isoformat(), "to": month[1].isoformat(), "locality": locality})
    return reports_e2e.json_request(analytics_base + "/api/analytics/reports/summary?" + query, token=token)


def published_summary(analytics_base, token, month, locality):
    status, body = summary(analytics_base, token, month, locality)
    reports_e2e.assert_status(status, 200, "Analytics summary")
    if body["privacy"]["suppressed"]:
        return None, body
    return body, body


def check_search_propagation(search_base, nonce, ids):
    def observe():
        page = search(search_base, nonce)
        found = [item["id"] for item in page["items"]]
        return set(found) == ids and len(found) == len(ids) and page["totalElements"] == len(ids), {
            "found": len(found), "total": page["totalElements"]}
    eventually(observe, "the five reports in public Search")
    print(f"PASS: Search is public and indexed exactly the {len(ids)} new reports once each")


def check_versions(api_base, search_base, owner, report_id, nonce):
    marker = "hm38v" + secrets.token_hex(4)
    for step in ("first", "second"):
        status, _ = reports_e2e.json_request(
            api_base + f"/api/reports/{report_id}", method="PATCH", token=owner,
            value={"description": f"Automated HM-38 QA integration report {nonce} {marker} {step} update."})
        reports_e2e.assert_status(status, 200, f"Owner {step} update")

    def observe():
        items = search(search_base, marker)["items"]
        return len(items) == 1 and items[0]["id"] == report_id and "second update" in items[0]["description"], [
            (item["id"], item["description"][-20:]) for item in items]
    eventually(observe, "the newest version of the updated report in Search")
    print("PASS: two updates leave one Search document holding the newest version")


def check_analytics_access(analytics_base, user_token, month, locality):
    status, _ = summary(analytics_base, None, month, locality)
    reports_e2e.assert_status(status, 401, "Anonymous Analytics request")
    status, _ = summary(analytics_base, user_token, month, locality)
    reports_e2e.assert_status(status, 200, "USER Analytics request")
    print("PASS: Analytics rejects anonymous requests (401) and accepts a USER (200)")


def check_same_figures(analytics_base, user_token, org_token, month, locality):
    expected, _ = published_summary(analytics_base, org_token, month, locality)
    body, _ = published_summary(analytics_base, user_token, month, locality)
    if body is None or expected is None or body["data"] != expected["data"] or body["privacy"] != expected["privacy"]:
        raise AssertionError("A USER does not receive the same figures as an ORGANIZATION user.")
    print("PASS: a USER receives the same figures and the same privacy protection")


def check_analytics_counts(analytics_base, org_token, month, locality, closed):
    def observe():
        body, raw = published_summary(analytics_base, org_token, month, locality)
        if body is None:
            return False, {"suppressed": True, "minimumGroupSize": raw["privacy"]["minimumGroupSize"]}
        data = body["data"]
        status = data.get("status") or {}
        ok = data["totalReports"] == COHORT and (status.get("closed") == COHORT if closed else True)
        return ok, {"total": data["totalReports"], "status": status, "dataStatus": body["dataStatus"]}
    observed = eventually(observe, f"Analytics to count {COHORT} reports" + (" as closed" if closed else ""))
    return observed


def back_in_app(origin):
    """URL predicate: the web app itself, not Keycloak (same origin, under /auth) or the callback."""
    return lambda url: (url.startswith(origin + "/") and not url.startswith(origin + "/auth/")
                        and "/oidc/callback" not in url)


def check_web(origin, nonce, month, locality, org):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_context().new_page()
            page.goto(f"{origin}/reports?" + urllib.parse.urlencode({"q": nonce}), wait_until="domcontentloaded")
            expect(page.locator("article.report-card")).to_have_count(COHORT, timeout=30000)
            if page.locator(".search-unavailable").count():
                raise AssertionError("The web app fell back to the Reports listing instead of using Search.")
            print("PASS: the deployed web app lists the five Search results")

            context = browser.new_context()
            page = context.new_page()
            page.goto(f"{origin}/login", wait_until="domcontentloaded")
            page.locator("#username").fill(org[0])
            page.locator("#password").fill(org[1])
            page.locator("#kc-login").click()
            page.wait_for_url(back_in_app(origin), timeout=30000)
            months = month[0].strftime("%Y-%m")
            page.goto(f"{origin}/analytics?" + urllib.parse.urlencode(
                {"from": months, "to": months, "locality": locality}), wait_until="domcontentloaded")
            # The first visit has a token without the analytics audience. The page asks before it returns to Keycloak for it.
            page.get_by_role("button", name="Confirmar acceso").click(timeout=30000)
            tile = page.locator(".stat-tile", has_text="Reportes en el periodo").locator(".stat-value")
            expect(tile).to_have_text(str(COHORT), timeout=60000)
            print("PASS: the deployed dashboard shows the cohort to an ORGANIZATION user (with scope step-up)")
            page.get_by_role("button", name="Salir").click()
            # The link also appears for a moment before Keycloak answers. Only the return to the home page proves the sign-out.
            page.wait_for_url(origin + "/", timeout=30000)
            expect(page.get_by_role("link", name="Iniciar sesión")).to_be_visible(timeout=30000)
        finally:
            browser.close()


def run():
    origin = https_base("E2E_API_BASE_URL", "https://qa.huellamap.dynv6.net")
    issuer = https_base("IDENTITY_ISSUER", origin + "/auth/realms/huellamap")
    search_base = https_base("QA_SEARCH_API_BASE_URL", origin)
    analytics_base = https_base("QA_ANALYTICS_API_BASE_URL", origin)
    user_a = (env("QA_E2E_USER_A_USERNAME"), env("QA_E2E_USER_A_PASSWORD"))
    user_b = (env("QA_E2E_USER_B_USERNAME"), env("QA_E2E_USER_B_PASSWORD"))
    org = (env("QA_E2E_ORG_USERNAME"), env("QA_E2E_ORG_PASSWORD"))
    if len({user_a[0], user_b[0], org[0]}) != 3:
        raise AssertionError("The three QA accounts must be distinct.")
    month = current_month()

    with urllib.request.urlopen(issuer + "/.well-known/openid-configuration", timeout=20) as response:
        discovery = json.loads(response.read().decode("utf-8"))
    if discovery.get("issuer") != issuer:
        raise AssertionError("The configured OIDC issuer does not match realm discovery.")

    redirect = urllib.parse.urlsplit(oidc.REDIRECT_URI)
    callback = http.server.HTTPServer(("127.0.0.1", redirect.port), oidc.CallbackHandler)
    threading.Thread(target=callback.serve_forever, daemon=True).start()
    sessions, ids, owner, completed = [], [], None, False
    started = datetime.datetime.now(datetime.timezone.utc)
    try:
        owner_tokens, _ = oidc.submit_authorization("login", discovery, issuer, *user_a, None)
        sessions.append(owner_tokens)
        user_tokens, user_claims = oidc.submit_authorization(
            "login", discovery, issuer, *user_b, None, extra_scopes=(ANALYTICS_SCOPE,))
        sessions.append(user_tokens)
        org_tokens, org_claims = oidc.submit_authorization(
            "login", discovery, issuer, *org, None, extra_scopes=(ANALYTICS_SCOPE,))
        sessions.append(org_tokens)
        org_roles = set(org_claims.get("realm_access", {}).get("roles", []))
        audiences = org_claims.get("aud")
        audiences = {audiences} if isinstance(audiences, str) else set(audiences or [])
        if "ORGANIZATION" not in org_roles or "ADMIN" in org_roles:
            raise AssertionError("QA_E2E_ORG must hold ORGANIZATION and, for least privilege, not ADMIN.")
        if "analytics-service" not in audiences:
            raise AssertionError(f"The {ANALYTICS_SCOPE} scope did not add the analytics-service audience.")
        if set(user_claims.get("realm_access", {}).get("roles", [])) & {"ORGANIZATION", "ADMIN"}:
            raise AssertionError("QA_E2E_USER_B must hold only USER for the Analytics check.")
        print("PASS: USER and ORGANIZATION sign-in with the analytics audience scope")
        owner = owner_tokens["access_token"]

        nonce = "hm38" + secrets.token_hex(5)
        locality = f"HM38-{nonce}"
        ids = [create_report(origin, owner, nonce, locality) for _ in range(COHORT)]
        print(f"PASS: created {COHORT} reports for locality {locality}")

        check_search_propagation(search_base, nonce, set(ids))
        check_analytics_access(analytics_base, user_tokens["access_token"], month, locality)
        observed = check_analytics_counts(analytics_base, org_tokens["access_token"], month, locality, closed=False)
        quarantine_before = observed["dataStatus"].get("openQuarantine") or 0
        print(f"PASS: Analytics counts exactly {COHORT} new reports for the ORGANIZATION user")
        check_same_figures(analytics_base, user_tokens["access_token"], org_tokens["access_token"], month, locality)

        check_web(origin, nonce, month, locality, org)
        check_versions(origin, search_base, owner, ids[0], nonce)

        for report_id in ids:
            status, closed = reports_e2e.json_request(
                origin + f"/api/reports/{report_id}/close", method="POST", token=owner,
                value={"reason": "EXPIRED", "note": "Automated HM-38 cleanup."})
            reports_e2e.assert_status(status, 200, "Owner close report")
        closed_ids, ids = ids, []

        eventually(lambda: (search(search_base, nonce)["totalElements"] == 0, None),
                   "closed reports to leave Search")
        print("PASS: closed reports leave Search")
        observed = check_analytics_counts(analytics_base, org_tokens["access_token"], month, locality, closed=True)
        if (observed["dataStatus"].get("openQuarantine") or 0) > quarantine_before:
            raise AssertionError("Analytics quarantined events of this run.")
        print(f"PASS: after {COHORT * 2 + 2} events Analytics still counts {COHORT} reports, all closed, "
              "with no new quarantined event")

        finished = datetime.datetime.now(datetime.timezone.utc)
        print("n8n correlation (check automation.event_receipt in the private QA n8n database): "
              f"reports={','.join(closed_ids)} window={started.isoformat()}..{finished.isoformat()}")
        completed = True
    finally:
        try:
            for report_id in ids:  # cleanup when a check failed before closing the reports
                reports_e2e.json_request(origin + f"/api/reports/{report_id}/close", method="POST", token=owner,
                                         value={"reason": "EXPIRED", "note": "Automated HM-38 cleanup."})
            for tokens in sessions:
                oidc.logout_and_assert_refresh_revoked(discovery, tokens["refresh_token"])
            print("PASS: refresh tokens revoked at logout")
        except Exception:
            if completed:
                raise  # a failed logout is a failure; after another failure, keep the original error
        finally:
            callback.shutdown()
            callback.server_close()
    print("PASS: HM-38 live QA integration")


if __name__ == "__main__":
    run()
