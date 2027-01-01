#!/usr/bin/env python3
"""Live QA checks that session 2A did not cover (HM-57, docs/qa-migration-session-2.md). It runs against deployed services, with
disposable accounts and synthetic reports. An administrator approves the organization by hand: this test never has that role.

    python tests/e2e/test_qa_new_services_e2e.py apply                 a new organization. Prints its name and its identifier
    python tests/e2e/test_qa_new_services_e2e.py organization <id>     batch, repetition, export and its privacy; closes its reports
        --webhook-url <https address>  --webhook-port 8099             also the signed messages, through a public address of the owner
    python tests/e2e/test_qa_new_services_e2e.py analytics <month> <total> <closed>     for example 2026-11 38 13
    python tests/e2e/test_qa_new_services_e2e.py external <post text>  a post that an administrator published is public once

The batches need `events --set organization_batches=on`. Environment: the same as test_qa_integration_e2e.py. The suites share the port of the
local sign-in, so run them one after another.
"""
import argparse
import calendar
import contextlib
import csv
import datetime
import hashlib
import hmac
import http.server
import io
import json
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid

import test_qa_integration_e2e as live

request, json_request, assert_status = live.reports_e2e.request, live.reports_e2e.json_request, live.reports_e2e.assert_status
FIELDS = "type,species,sex,size,ageRange,colors,description,locality,latitude,longitude,locationAccuracyMeters"
MAXIMUM_AGE = 300


def check(name, condition, detail=""):
    if not condition:
        raise AssertionError(f"{name}. {detail}")
    print(f"PASS: {name}", flush=True)


def verified(secret, signature, body, now):
    """The verification that docs/organization-service.md asks of a receiver."""
    parts = dict(part.split("=", 1) for part in signature.split(",") if "=" in part)
    if not parts.get("t", "").isdigit() or abs(now - int(parts["t"])) > MAXIMUM_AGE:
        return False
    wanted = hmac.new(secret.encode(), parts["t"].encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(wanted, parts.get("v1", ""))


@contextlib.contextmanager
def receiver(port):
    """Receives the messages. The first one is refused on purpose, so the service must repeat it."""
    received = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 65536))
            received.append({"id": self.headers.get("X-HuellaMap-Delivery"), "event": self.headers.get("X-HuellaMap-Event"),
                             "signature": self.headers.get("X-HuellaMap-Signature", ""), "body": body, "time": time.time()})
            self.send_response(500 if len(received) == 1 else 204)
            self.end_headers()

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield received
    finally:
        server.shutdown()


@contextlib.contextmanager
def sign_in(origin):
    """Gives a function that signs in one account with the audience of a service, and closes every session at the end."""
    issuer = live.https_base("IDENTITY_ISSUER", origin + "/auth/realms/huellamap")
    with urllib.request.urlopen(issuer + "/.well-known/openid-configuration", timeout=20) as response:
        discovery = json.load(response)
    port = urllib.parse.urlsplit(live.oidc.REDIRECT_URI).port
    callback = http.server.HTTPServer(("127.0.0.1", port), live.oidc.CallbackHandler)
    threading.Thread(target=callback.serve_forever, daemon=True).start()
    sessions = []

    def token(user, service):
        found, _ = live.oidc.submit_authorization("login", discovery, issuer, live.env(f"QA_E2E_{user}_USERNAME"),
                                                  live.env(f"QA_E2E_{user}_PASSWORD"), None, extra_scopes=(f"{service}-service-audience",))
        sessions.append(found["refresh_token"])
        return found["access_token"]
    try:
        yield token
    finally:
        for refresh in sessions:
            request(discovery["end_session_endpoint"], "POST", None, urllib.parse.urlencode(
                {"client_id": live.oidc.CLIENT_ID, "refresh_token": refresh}).encode(), "application/x-www-form-urlencoded")
        callback.shutdown()


def wait(what, probe, seconds=180):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := probe():
            return value
        time.sleep(3)
    raise AssertionError(f"After {seconds} s: {what}")


def upload(origin, path, token, batch, content):
    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="batch.csv"\r\nContent-Type: text/csv\r\n\r\n').encode()
    status, _, _ = request(f"{origin}{path}/batches/{batch}", "PUT", token, body + content + f"\r\n--{boundary}--\r\n".encode(),
                           f"multipart/form-data; boundary={boundary}")
    return status


def apply(origin):
    with sign_in(origin) as token:
        owner = token("ORG", "organization")
        name = "Refugio de prueba QA " + datetime.datetime.now().strftime("%Y%m%d-%H%M")
        status, created = json_request(origin + "/api/organizations", "POST", owner, {
            "name": name, "kind": "SHELTER", "locality": "Quito", "about": "Organización de prueba, sin datos reales"})
        assert_status(status, 201, "Apply for an organization")
        decision = f"{origin}/api/organizations/admin/{created['id']}/status"
        check("it cannot approve itself", json_request(decision, "PUT", owner, {"status": "APPROVED", "reason": "Prueba"})[0] == 403)
        check("without approval it cannot send batches",
              upload(origin, f"/api/organizations/{created['id']}", owner, uuid.uuid4(), b"type\nLOST\n") == 403)
    print(f"Approve it as ADMIN in {origin}/admin/organizations: {name}\n{created['id']}")


def organization(origin, identifier, webhook_url=None, webhook_port=8099):
    path = f"/api/organizations/{uuid.UUID(identifier)}"
    mark = "lote" + uuid.uuid4().hex[:10]
    place = f"Prueba {mark}"

    def row(number, kind="FOUND"):
        return f"{kind},DOG,MALE,Mediano,Adulto,negro|blanco,{mark} fila {number},{place},{-0.213 + number * .0001:.4f},-78.401,50\n"

    def total():
        return live.search(origin, mark)["totalElements"]

    content = (FIELDS + "\n" + row(1) + row(2) + row(3) + row(4, "NOTATYPE")).encode()
    with sign_in(origin) as token, (receiver(webhook_port) if webhook_url else contextlib.nullcontext()) as received:
        owner, outsider = token("ORG", "organization"), token("USER_B", "organization")

        def get(resource, user=owner):
            return json_request(origin + path + resource, token=user)

        check("the organization is approved", get("")[1].get("status") == "APPROVED")
        secret = None
        if webhook_url:
            for private in ("https://127.0.0.1/hook", "http://example.org/hook"):
                status, _ = json_request(origin + path + "/webhook", "PUT", owner, {"url": private})
                # A name or an IP of a private network can be saved, and then the delivery is refused. Plain HTTP is never saved.
                check(f"{private.split(':')[0]} address: {status}", status == 400 if private.startswith("http:") else status in (200, 400))
            status, saved = json_request(origin + path + "/webhook", "PUT", owner, {"url": webhook_url})
            assert_status(status, 200, "Save the webhook")
            secret = saved["secret"]
        published = []
        try:
            batch = uuid.uuid4()
            check("an outsider cannot send a batch", upload(origin, path, outsider, uuid.uuid4(), content) in (403, 404))
            check("the batch is accepted", upload(origin, path, owner, batch, content) == 202)
            state = wait("the end of the batch", lambda: (lambda body: body if body.get("status") in (
                "COMPLETED", "FAILED", "CANCELLED") else None)(get(f"/batches/{batch}")[1]))
            rows = {kind: len(get(f"/batches/{batch}/rows?status={kind}&size=100")[1]) for kind in ("CREATED", "REJECTED")}
            check("three rows are reports and the wrong one is explained",
                  (state["status"], rows) == ("COMPLETED", {"CREATED": 3, "REJECTED": 1}), (state["status"], rows))
            wait("the three reports in Search", lambda: total() == 3)
            published = [item["id"] for item in live.search(origin, mark)["items"]]
            check("the same batch again is accepted", upload(origin, path, owner, batch, content) == 202)
            check("another file with its number, or its file with another number, is refused", (
                upload(origin, path, owner, batch, (FIELDS + "\n" + row(9)).encode()),
                upload(origin, path, owner, uuid.uuid4(), content)) == (409, 409))

            status, export = json_request(origin + path + "/exports", "POST", owner, {"types": ["FOUND"], "species": ["DOG"], "locality": place})
            assert_status(status, 202, "Ask for an export")
            resource = f"/exports/{export['id']}"
            wait("the export", lambda: get(resource)[1].get("status") == "READY")
            status, data, _ = request(origin + path + resource + "/file", token=owner)
            assert_status(status, 200, "Read the export")
            text = data.decode("utf-8-sig")
            exported = list(csv.DictReader(io.StringIO(text)))
            check("the export has exactly the three public reports", {line["id"] for line in exported} == set(published) and len(exported) == 3,
                  len(exported))
            check("the export has no description, publisher or organization",
                  not any(word in text for word in ("description", "publisher", "organizationId", f"{mark} fila", identifier)))
            check("an outsider cannot read the export", all(get(resource + end, outsider)[0] in (403, 404) for end in ("", "/items")))
            check("without a session there is no export", request(origin + path + resource + "/file")[0] == 401)
            if webhook_url:
                deliveries(received, secret, mark)
        finally:
            fresh = token("ORG", "organization")
            closed = [json_request(f"{origin}/api/reports/{report}/close", "POST", fresh, {"reason": "EXPIRED", "note": "Prueba"})[0]
                      for report in published]
            if webhook_url:
                request(origin + path + "/webhook", "DELETE", fresh)
        check("the reports of the test are closed", closed == [200] * 3, closed)
        wait("the closed reports to leave Search", lambda: total() == 0)
        check("they leave Search", True)


def deliveries(received, secret, mark):
    """Two events; the first message was refused once, so it arrives again with the same identifier."""
    wait("the messages of the batch and of the export", lambda: {row["event"] for row in received} >= {
        "batch.finished", "export.finished"} and len(received) >= 3, 600)
    check("every message has a valid signature", all(verified(secret, row["signature"], row["body"], row["time"]) for row in received))
    first = received[0]
    check("a changed message, or another secret, is refused", not verified(secret, first["signature"], first["body"] + b" ", first["time"])
          and not verified("whsec_other", first["signature"], first["body"], first["time"]))
    check("the refused message arrives again with the same identifier", sum(row["id"] == first["id"] for row in received) == 2)
    check("the messages only have identifiers and totals", not any(mark.encode() in row["body"] for row in received))


def closed_agrees(status, total, closed, privacy):
    """Analytics withholds a group of 1 to minimumGroupSize - 1 reports, and a second one so that the first cannot be calculated. Then the
    visible groups and the expected closed ones must still fit in the total."""
    visible = sum(value for value in status.values() if value is not None)
    if status["closed"] is not None:
        return status["closed"] == closed and visible <= total and (visible == total or None in status.values())
    hidden = [name for name, value in status.items() if value is None]
    rest = total - visible - closed
    return len(hidden) >= 2 and privacy["withheldValues"] >= len(hidden) and rest > 0 and (
        0 < closed < privacy["minimumGroupSize"] or 0 < rest < privacy["minimumGroupSize"])


def analytics(origin, month, total, closed):
    """total: reports of that complete month without the removed ones, as Reports has them."""
    first = datetime.date.fromisoformat(month + "-01")
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    if last >= datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-5))).date():
        raise AssertionError("Choose a complete month")
    query = urllib.parse.urlencode({"from": first, "to": last})
    with sign_in(origin) as token:
        user, partner = token("USER_B", "analytics"), token("ORG", "analytics")
        address = f"{origin}/api/analytics/reports/"
        assert_status(json_request(address + "summary?" + query)[0], 401, "Analytics without a session")
        (status, body), (_, same) = (json_request(address + "summary?" + query, token=who) for who in (user, partner))
        assert_status(status, 200, "Analytics of the month")
        check("the month is not withheld", not body["privacy"]["suppressed"])
        data = body["data"]
        check(f"{month}: Analytics has the {total} reports of Reports", data["totalReports"] == total, data["totalReports"])
        check(f"{month}: {closed} of them closed, or hidden by the privacy protection",
              closed_agrees(data["status"], total, closed, body["privacy"]), data["status"])
        check("a USER and an ORGANIZATION receive the same figures", data == same["data"])
        status, _ = json_request(address + "dashboard?" + query, token=user)
        assert_status(status, 200, "Dashboard of the month")
        print("PASS: the dashboard of the month answers")


def external(origin, text):
    """After an administrator published one post. Its detail links to the original on purpose: people make contact there."""
    items = live.search(origin, text)["items"]
    check("the published post is in Search exactly once", len(items) == 1, len(items))
    status, body, _ = request(f"{origin}/api/reports/{items[0]['id']}")
    assert_status(status, 200, "Public detail")
    report = json.loads(body)
    public = json.dumps([report, items]).lower()
    check("the public answers have no publisher or organization", not any(word in public for word in ("publisherid", "organizationid")))
    check("its text has no phone, email or link", not re.search(r"\d[\d \-]{6,}\d|\S@\S|https?:", report["description"]))
    for path in ("/api/reports/admin/external-posts", "/api/scraper/status"):
        with sign_in(origin) as token:
            answers = [request(origin + path)[0], request(origin + path, token=token("USER_B", "organization"))[0]]
        check(f"{path} is closed to the public and to a USER", all(answer in (401, 403, 404) for answer in answers), answers)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("apply")
    command = commands.add_parser("organization")
    command.add_argument("identifier")
    command.add_argument("--webhook-url")
    command.add_argument("--webhook-port", type=int, default=8099)
    command = commands.add_parser("analytics")
    command.add_argument("month")
    command.add_argument("total", type=int)
    command.add_argument("closed", type=int)
    commands.add_parser("external").add_argument("text")
    args = vars(parser.parse_args())
    globals()[args.pop("command")](live.https_base("E2E_API_BASE_URL", "https://qa.huellamap.dynv6.net"), **args)


if __name__ == "__main__":
    main()
