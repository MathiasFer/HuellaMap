#!/usr/bin/env python3
"""HM-58: business flows of the nine services on the disposable candidate stack (scripts/candidate-stack.sh).

Direct publication       Reports -> Kafka -> Search and Map, with an edit, a closure and the refusals.
External publication     Scraper -> Enrichment -> Deduplication -> Reports -> ADMIN decision -> Search and Map, and its withdrawal.
                         Nothing is published without a person.
Organization             application, approval, batch of 40 rows with errors, safe repetition, export with a filter, and the refusals.
Load (--burst)           the 50 synthetic posts of the Scraper's tests, assessed within a limit and without dead letters.

Every request goes through the HTTPS gateway of the stack. The posts are synthetic, and nothing leaves the computer.
Environment: the file candidate.env of the stack.
"""
import csv
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.parse
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/e2e"))
import test_reports_api_e2e as http  # noqa: E402

ORIGIN = os.environ.get("CANDIDATE_ORIGIN", "")
RUN = uuid.uuid4().hex[:8]
VIEW = "west=-78.60&south=-0.30&east=-78.35&north=-0.10&zoom=13"
EXTERNAL = "/api/reports/admin/external-posts"
QUEUES = ("enrichment", "deduplication", "reports", "organization")
_tokens = {}


def check(name, condition, detail=""):
    if not condition:
        raise AssertionError(f"{name}. {detail}")
    print(f"PASS: {name}", flush=True)


def token(user, *services):
    """A new sign-in when the previous token is about to end."""
    value, ends = _tokens.get((user, services), (None, 0))
    if ends < time.time():
        body = urllib.parse.urlencode({
            "grant_type": "password", "client_id": "candidate-load", "username": os.environ[f"QA_E2E_{user}_USERNAME"],
            "password": os.environ[f"QA_E2E_{user}_PASSWORD"],
            "scope": " ".join(("openid", *(f"{name}-service-audience" for name in services)))}).encode()
        status, content, _ = http.request(ORIGIN + "/auth/realms/huellamap/protocol/openid-connect/token", "POST", None, body,
                                          "application/x-www-form-urlencoded")
        http.assert_status(status, 200, f"Sign-in of {user}")
        value = json.loads(content)["access_token"]
        _tokens[user, services] = value, time.time() + 200
    return value


def call(method, path, user=None, value=None, service="reports"):
    return http.json_request(ORIGIN + path, method, token(user, service) if user else None, value)


def expect(wanted, method, path, user=None, value=None, service="reports"):
    status, body = call(method, path, user, value, service)
    if status != wanted:
        raise AssertionError(f"{method} {path} as {user}: expected {wanted}, received {status}. {str(body)[:500]}")
    return body


def multipart(method, path, user, service, name, filename, kind, content):
    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
            f"Content-Type: {kind}\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
    status, answer, _ = http.request(ORIGIN + path, method, token(user, service), body, f"multipart/form-data; boundary={boundary}")
    return status, json.loads(answer) if answer else None


def wait(what, probe, seconds=90, every=1):
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        value = probe()
        if value:
            return value, round(time.monotonic() - started, 1)
        time.sleep(every)
    raise AssertionError(f"After {seconds} s: {what}")


def compose(*arguments, data=None):
    command = ["docker", "compose", "-f", str(ROOT / "tests/ephemeral/compose.yaml"), "-f", str(ROOT / "tests/ephemeral/new-services.yaml"),
               "--profile", "tools", *arguments]
    result = subprocess.run(command, input=data, capture_output=True)
    if result.returncode:
        raise AssertionError(f"{arguments[0]} failed: {result.stderr.decode(errors='replace')[-1500:]}")
    return result.stdout.decode()


def dead_letters():
    rows = compose("exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "messages").splitlines()
    count = dict(row.split("\t") for row in rows if row.startswith("candidate."))
    return {name: int(count[f"candidate.{name}.dlq"]) for name in QUEUES}


def scrape(posts):
    output = compose("run", "--rm", "-T", "--no-deps", "scraper-service", data=json.dumps(posts).encode())
    return json.loads(output.strip().splitlines()[-1])


def total(query):
    return expect(200, "GET", "/api/search/reports?" + urllib.parse.urlencode({**query, "size": 1}))["totalElements"]


def found(text):
    items = expect(200, "GET", "/api/search/reports?" + urllib.parse.urlencode({"q": text, "size": 50}))["items"]
    return {item["id"] for item in items}


def on_map():
    return {point["id"] for group in expect(200, "GET", f"/api/map/reports?{VIEW}")["groups"] for point in group["reports"]}


def native(user, **changes):
    report = {"type": "LOST", "species": "DOG", "sex": "FEMALE", "size": "Mediano", "ageRange": "Adulto", "colors": ["café"],
              "description": f"Reporte de prueba {RUN}", "latitude": -0.1822, "longitude": -78.4843, "locationAccuracyMeters": 20,
              "locality": "La Carolina", **changes}
    status, body = multipart("POST", "/api/reports", user, "reports", "report", "report.json", "application/json",
                             json.dumps(report).encode())
    http.assert_status(status, 201, "Create a report", str(body).encode())
    return body["id"]


def direct_publication():
    mark = f"directo{RUN}"
    report = native("USER_A", description=f"Perrita café {mark}")
    _, search = wait("the report in Search", lambda: report in found(mark))
    _, map_seconds = wait("the report on the map", lambda: report in on_map())
    check(f"a report reaches Search ({search} s) and the map ({map_seconds} s after)", True)
    edited = f"editado{RUN}"
    status, _ = call("PATCH", f"/api/reports/{report}", "USER_B", {"description": edited})
    check("another account cannot edit it", status in (403, 404), status)
    expect(200, "PATCH", f"/api/reports/{report}", "USER_A", {"description": f"Perrita café {edited}"})
    wait("the edit in Search", lambda: report in found(edited))
    check("Search has only the last version", report not in found(mark))
    expect(200, "POST", f"/api/reports/{report}/close", "USER_A", {"reason": "REUNITED"})
    wait("the closed report to leave Search and the map", lambda: report not in found(edited) and report not in on_map())
    check("a closed report leaves Search and the map", True)


def external_publication():
    before = dead_letters()
    # The number of a post decides its identifier. A repetition of this test on the same stack needs other posts.
    base = int(RUN[:6], 16) * 10
    text = f"Se perdió una perrita café mediana con collar rojo y placa {RUN} cerca del parque La Carolina"
    copied = native("USER_A", description=text)
    time.sleep(5)  # Deduplication reads the native report from Kafka before the posts arrive.
    posts = [text + ". Contactar al 0987654321",
             f"Se perdió un gato gris atigrado macho muy tímido con arnés azul {RUN} en Cumbayá",
             f"Vendo muebles de sala {RUN} en buen estado, precio negociable, entrega a domicilio"]
    result = scrape([{"number": base + index, "text": value} for index, value in enumerate(posts)])
    check("the Scraper sends the three posts", (result["failed"], result["sent"], result["not_sent"]) == (0, 3, 0), result)

    def candidates():
        rows = expect(200, "GET", f"{EXTERNAL}?size=50", "ADMIN")
        return {number: row for row in rows for number in (base, base + 1) if row["sourceUrl"].endswith(f"/{1000 + number}/")}

    rows, seconds = wait("the two animals in the moderation of Reports", lambda: (lambda value: value if len(value) == 2 else None)(candidates()))
    check(f"both animals reach the moderation ({seconds} s)", True)
    duplicate, cat = rows[base], rows[base + 1]
    check("the copy of a native report is recognized", duplicate["duplicateOf"]["id"] == copied, duplicate["result"])
    check("nothing is published without a person", all(row["state"] == "PENDING" for row in rows.values()) and
          found(f"tímido {RUN}") == set())
    check("automatic publication cannot be turned on", call("PUT", f"{EXTERNAL}/settings", "ADMIN", {"autoPublish": True})[0] == 409)
    for service, path in (("enrichment", "/api/enrichment/posts?limit=1"), ("deduplication", "/api/deduplication/assessments?limit=1")):
        answers = [call("GET", path)[0], call("GET", path, "USER_A", service=service)[0], call("GET", path, "ADMIN", service=service)[0]]
        check(f"only an administrator reads {service}", answers == [401, 403, 200], answers)
    check("only an administrator reads the moderation",
          [call("GET", EXTERNAL)[0], call("GET", EXTERNAL, "USER_A")[0], call("GET", EXTERNAL, "ORG")[0]] == [401, 403, 403])

    def decide(row, action, wanted=200):
        current = expect(200, "GET", f"{EXTERNAL}/{row['postId']}", "ADMIN")
        return expect(wanted, "POST", f"{EXTERNAL}/{row['postId']}/decisions", "ADMIN",
                      {"action": action, "revision": current["revision"], "note": "Prueba del candidato"})

    check("the copy only adds its source to the native report", decide(duplicate, "ADD_SOURCE")["reportId"] == copied)
    published = decide(cat, "PUBLISH")["reportId"]
    detail = expect(200, "GET", f"/api/reports/{published}")
    check("the publication shows its source and no contact data",
          detail["origin"]["external"] and "publisherId" not in detail and "0987654321" not in json.dumps(detail))
    wait("the publication in Search and on the map", lambda: published in found(f"tímido {RUN}") and published in on_map())
    check("the publication reaches Search and the map", True)
    decide(cat, "PUBLISH", 409)
    decide(cat, "WITHDRAW")
    wait("the withdrawn publication to disappear", lambda: published not in found(f"tímido {RUN}") and published not in on_map())
    check("a withdrawn publication leaves Search and the map", True)
    check("no message ended in a dead letter queue", dead_letters() == before, dead_letters())
    expect(200, "POST", f"/api/reports/{copied}/close", "USER_A", {"reason": "EXPIRED", "note": "Prueba"})


def approved_organization():
    """A disposable organization of the ORG account."""
    created = expect(201, "POST", "/api/organizations", "ORG", {"name": f"Refugio {RUN}", "kind": "SHELTER", "locality": "Quito",
                                                               "about": "Organización de prueba"}, "organization")
    path = f"/api/organizations/{created['id']}"
    status, _ = multipart("PUT", f"{path}/batches/{uuid.uuid4()}", "ORG", "organization", "file", "b.csv", "text/csv", b"type\nLOST\n")
    check("an organization without approval cannot send batches", status == 403, status)
    decision = f"/api/organizations/admin/{created['id']}/status"
    expect(403, "PUT", decision, "ORG", {"status": "APPROVED", "reason": "Prueba"}, "organization")
    expect(200, "PUT", decision, "ADMIN", {"status": "APPROVED", "reason": "Prueba"}, "organization")
    return path


def organization_batch_and_export():
    path = approved_organization()
    mark = f"Lote{RUN}"
    header = "type,species,sex,size,ageRange,colors,description,locality,latitude,longitude,locationAccuracyMeters\n"

    def row(index):
        return (f"{'NOTATYPE' if index % 20 == 0 else 'FOUND'},{'CAT' if index % 4 == 1 else 'DOG'},MALE,Mediano,Adulto,negro|blanco,"
                f"{mark} fila {index},Tumbaco{RUN},{-0.213 + index * .0001:.4f},-78.401,50\n")

    content, batch = (header + "".join(map(row, range(1, 41)))).encode(), uuid.uuid4()

    def upload(identifier, data, user="ORG"):
        return multipart("PUT", f"{path}/batches/{identifier}", user, "organization", "file", "b.csv", "text/csv", data)

    check("only its members send batches", all(upload(uuid.uuid4(), content, user)[0] in (403, 404) for user in ("ORG_B", "USER_A", "ADMIN")))
    status, answer = upload(batch, content)
    http.assert_status(status, 202, "Send the batch", str(answer).encode())

    def finished():
        state = expect(200, "GET", f"{path}/batches/{batch}", "ORG", service="organization")
        return state if state["status"] in ("COMPLETED", "FAILED", "CANCELLED") else None

    state, seconds = wait("the batch", finished, 120)

    def rows(kind):
        return len(expect(200, "GET", f"{path}/batches/{batch}/rows?status={kind}&size=100", "ORG", service="organization"))

    check(f"38 rows are reports and the 2 wrong ones are explained ({seconds} s)",
          (state["status"], rows("CREATED"), rows("REJECTED")) == ("COMPLETED", 38, 2), state)
    wait("the 38 reports in Search", lambda: total({"q": mark}) == 38, 120)
    check("the same batch again creates nothing", upload(batch, content)[0] == 202)
    check("another file with the same number is refused, and the same file with another number too",
          (upload(batch, header.encode() + row(1).encode())[0], upload(uuid.uuid4(), content)[0]) == (409, 409))
    time.sleep(3)
    check("Search still has 38 reports", total({"q": mark}) == 38)
    listing = json.dumps(expect(200, "GET", "/api/reports?size=50"))
    check("the public list shows neither the organization nor the publisher",
          not any(word in listing for word in ("organizationId", "publisherId", path.rsplit("/", 1)[1])))
    check("nobody reaches the internal operation from outside",
          call("POST", "/api/reports/organization-reports", "ORG", {})[0] == 404)

    selected = {"types": ["FOUND"], "species": ["CAT"], "locality": f"Tumbaco{RUN}"}
    export = expect(202, "POST", f"{path}/exports", "ORG", selected, "organization")
    wait("the export", lambda: expect(200, "GET", f"{path}/exports/{export['id']}", "ORG", service="organization")["status"] == "READY")
    status, data, _ = http.request(f"{ORIGIN}{path}/exports/{export['id']}/file", token=token("ORG", "organization"))
    http.assert_status(status, 200, "Read the export")
    text = data.decode("utf-8-sig")
    exported = list(csv.DictReader(io.StringIO(text)))
    expected = total({"type": "FOUND", "species": "CAT", "locality": f"Tumbaco{RUN}"})
    check(f"the export has the {expected} reports of its filter", expected > 0 and len(exported) == expected, len(exported))
    check("the export has no description, publisher or organization",
          not any(word in text for word in (mark, "description", "publisher", "organizationId")))
    check("another organization and a USER cannot read it",
          all(call("GET", f"{path}/exports/{export['id']}", user, service="organization")[0] in (403, 404) for user in ("ORG_B", "USER_A")))
    check("the organization queue has no dead letters", dead_letters()["organization"] == 0)


def burst(limit=240):
    """The load of the services without a public API: a complete run of the Scraper."""
    def assessed():
        return expect(200, "GET", "/api/deduplication/assessments?limit=1", "ADMIN", service="deduplication")["total"]

    before, dead = assessed(), dead_letters()
    result = scrape("fifty")
    check("the Scraper sends the 50 posts", (result["failed"], result["sent"], result["not_sent"]) == (0, 50, 0), result)
    _, seconds = wait("the 50 assessments", lambda: assessed() >= before + 50, limit)
    check(f"50 posts assessed in {seconds} s (limit {limit} s)", True)
    rows, _ = wait("their proposals in Reports", lambda: (lambda value: value if len(value) >= 50 else None)(
        expect(200, "GET", f"{EXTERNAL}?size=50", "ADMIN")), 60)
    check("all of them wait for a person", all(row["state"] == "PENDING" for row in rows))
    check("no message ended in a dead letter queue", dead_letters() == dead, dead_letters())


def main():
    if not ORIGIN.startswith("https://localhost:"):
        raise SystemExit("These flows create and withdraw data: they only run on the disposable candidate stack.")
    if sys.argv[1:] == ["--burst"]:
        burst()
    elif sys.argv[1:] == ["--organization"]:
        # For the load of its API. The last line is the identifier.
        print(approved_organization().rsplit("/", 1)[1])
    elif not sys.argv[1:]:
        direct_publication()
        external_publication()
        organization_batch_and_export()
        print("PASS: HM-58 flows of the nine services")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
