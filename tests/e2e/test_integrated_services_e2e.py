#!/usr/bin/env python3
"""HM-58: business flows of the nine services on the disposable candidate stack (scripts/candidate-stack.sh).

Direct publication       Reports -> Kafka -> Search and Map, with an edit, a closure and the refusals.
External collection      Scraper -> Enrichment -> Deduplication -> Reports. The candidate uses the test model of Enrichment, which is never
                         sure: every post must wait for a person.
External publication     From valid post.enriched events with high confidence, which that model does not produce: exact duplicate, related case,
                         ADMIN decisions, Search and Map, and a withdrawal. Nothing is published without a person.
Organization             application, approval, batch of 40 rows with errors, safe repetition, export with a filter, and the refusals.
Load (--burst)           the 50 synthetic posts of the Scraper's tests, assessed within a limit and without dead letters.

Every request goes through the HTTPS gateway of the stack. The posts are synthetic, and nothing leaves the computer.
Environment: the file candidate.env of the stack.
"""
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unicodedata
import urllib.parse
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/e2e"))
import test_reports_api_e2e as http  # noqa: E402

ORIGIN = os.environ.get("CANDIDATE_ORIGIN", "")
# Only letters: Reports refuses a text with a number that looks like a phone.
RUN = uuid.uuid4().hex[:10].translate(str.maketrans("0123456789", "ghijklmnop"))
# Each run has its own place, more than 30 km from the others: a repetition on the same stack must not look like the previous one. The geocoder of
# the stack (tests/ephemeral/geocoder.py) knows these names.
ROW, COLUMN = divmod(uuid.uuid4().int % 180, 12)
PLACE, LATITUDE, LONGITUDE = f"Zona {ROW} {COLUMN}", round(-3.9 + ROW * .34, 4), round(-79.9 + COLUMN * .34, 4)
VIEW = f"west={LONGITUDE - .12:.4f}&south={LATITUDE - .1:.4f}&east={LONGITUDE + .12:.4f}&north={LATITUDE + .1:.4f}&zoom=13"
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


def worker(posts):
    output = compose("run", "--rm", "-T", "--no-deps", "scraper-worker", data=json.dumps(posts).encode())
    return json.loads(output.strip().splitlines()[-1])


def scrape(posts):
    """An administrator asks for it, and the worker takes the request."""
    run = expect(202, "POST", "/api/scraper/collections", "ADMIN")
    result = worker(posts)
    last = expect(200, "GET", "/api/scraper/status", "ADMIN")["recent"][0]
    check("the administrator sees the end of the collection", (last["runId"], last["state"]) == (run["runId"], "COMPLETED"), last)
    return result


def collection_on_demand():
    for method, path in (("GET", "/api/scraper/status"), ("POST", "/api/scraper/collections")):
        expect(401, method, path)
        expect(403, method, path, "USER_A")
    check("only an administrator can ask for a collection", True)
    check("without a request the worker collects nothing", worker([{"number": 1, "text": "x"}])["state"] is None)
    expect(202, "POST", "/api/scraper/collections", "ADMIN")
    expect(409, "POST", "/api/scraper/collections", "ADMIN")
    check("a second request is refused while one is active", worker([])["state"] == "COMPLETED")
    now = expect(200, "GET", "/api/scraper/status", "ADMIN")
    since, first = (datetime.fromisoformat(value) for value in (now["pending"]["since"], now["earliestDate"]))
    check("the pending interval is at most 36 hours and never before the first day",
          since >= first and datetime.fromisoformat(now["pending"]["until"]) - since <= timedelta(hours=36), now["pending"])


def total(query):
    return expect(200, "GET", "/api/search/reports?" + urllib.parse.urlencode({**query, "size": 1}))["totalElements"]


def found(text):
    items = expect(200, "GET", "/api/search/reports?" + urllib.parse.urlencode({"q": text, "size": 50}))["items"]
    return {item["id"] for item in items}


def on_map():
    return {point["id"] for group in expect(200, "GET", f"/api/map/reports?{VIEW}")["groups"] for point in group["reports"]}


def native(user, **changes):
    report = {"type": "LOST", "species": "DOG", "sex": "FEMALE", "size": "Mediano", "ageRange": "Adulto", "colors": ["café"],
              "description": f"Reporte de prueba {RUN}", "latitude": LATITUDE, "longitude": LONGITUDE, "locationAccuracyMeters": 20,
              "locality": PLACE, **changes}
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


def details_of(rows, known):
    for row in rows:
        if row["postId"] not in known:  # Only the detail has the source.
            known[row["postId"]] = expect(200, "GET", f"{EXTERNAL}/{row['postId']}", "ADMIN")
    return known.values()


def external_collection():
    before = dead_letters()
    # The number of a post decides its identifier. A repetition of this test on the same stack needs other posts.
    base = uuid.uuid4().int % 10**8 * 10
    texts = [f"Se perdió una perrita café mediana con collar rojo y placa {RUN} cerca del parque La Carolina. Contactar al 0987654321",
             f"Se perdió un gato gris atigrado macho muy tímido con arnés azul {RUN} en Cumbayá",
             f"Vendo muebles de sala {RUN} en buen estado, precio negociable, entrega a domicilio"]
    result = scrape([{"number": base + index, "text": text} for index, text in enumerate(texts)])
    check("the Scraper sends the three posts", (result["state"], result["stored"], result["not_sent"]) == ("COMPLETED", 3, 0), result)
    known = {}

    def arrived():
        found_rows = [row for row in details_of(expect(200, "GET", f"{EXTERNAL}?size=50", "ADMIN"), known)
                      if any(source["url"].endswith(f"/{1000 + base + index}/") for source in row["sources"] for index in range(3))]
        return found_rows if len(found_rows) == 3 else None

    rows, seconds = wait("the three posts in the moderation of Reports", arrived)
    check(f"the three posts cross the four services ({seconds} s)", True)
    check("a doubtful analysis waits for a person", all(row["state"] == "PENDING" and row["needsReview"] and row["policyAction"] == "REVIEW"
                                                        for row in rows), [row["reasons"] for row in rows])
    check("the phone number of a post does not reach the moderation", "0987654321" not in json.dumps(rows))
    check("nothing was published", found(RUN) == set())
    check("no message ended in a dead letter queue", dead_letters() == before, dead_letters())


def text_hash(text):
    """The one that Enrichment writes (contracts/events/enrichment)."""
    plain = "".join(item for item in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(item))
    return hashlib.sha256(" ".join(re.findall("[a-z0-9]+", plain)).encode()).hexdigest()


def enriched(text, **animal):
    """The example of the contract, with a new post and high confidence."""
    event = json.loads((ROOT / "contracts/events/enrichment/v1/post.enriched.json").read_text(encoding="utf-8"))
    now, post = datetime.now(timezone.utc), str(uuid.uuid4())
    moment = "%Y-%m-%dT%H:%M:%SZ"
    event.update(eventId=str(uuid.uuid4()), aggregateId=post, occurredAt=now.strftime(moment))
    event["payload"].update(
        postId=post, correlationId=str(uuid.uuid4()), postedAt=(now - timedelta(hours=2)).strftime(moment), enrichedAt=now.strftime(moment),
        textHash=text_hash(text), sourceUrl=f"https://www.facebook.com/groups/100/posts/{int(post[:8], 16)}/", sharedIn=[],
        relevance={"relevant": True, "confidence": 0.97})
    values = {"type": "LOST", "species": "DOG", "sex": "FEMALE", "size": "Mediano", "colors": ["café"], "ageRange": "Adulto",
              "location": PLACE, "description": text, **animal}
    for name, value in values.items():
        event["payload"]["animal"][name] = {"value": value, "source": "AI", "confidence": 0.96,
                                            "evidence": {"kind": "TEXT", "quote": "texto sintético"}}
    return event


PUBLISH = """
import json, os, sys, pika
connection = pika.BlockingConnection(pika.URLParameters(os.environ["RABBITMQ_URL"]))
channel = connection.channel()
channel.confirm_delivery()
for event in json.load(sys.stdin):
    channel.basic_publish("candidate.work", "post.enriched", json.dumps(event, ensure_ascii=False).encode(), pika.BasicProperties(
        delivery_mode=2, message_id=event["eventId"], type=event["eventType"], correlation_id=event["payload"]["correlationId"],
        headers={"idempotency-key": event["aggregateId"]}), mandatory=True)
connection.close()
"""


def external_publication():
    before = dead_letters()
    text = f"Se perdió una perrita café mediana con collar rojo y placa {RUN} cerca del parque La Carolina en la mañana"
    copied = native("USER_A", description=text)
    wait("the native report in Search", lambda: copied in found(RUN))
    time.sleep(5)  # Deduplication reads the same topic, and its own index is not visible from outside.
    events = [enriched(text),
              enriched(f"Se perdió un gato gris atigrado muy tímido con arnés azul en la zona de Cumbayá {RUN}", species="CAT", sex="MALE",
                       colors=["gris"]),
              enriched(f"Encontré una perrita café mediana con collar rojo y placa {RUN} cerca del parque La Carolina en la mañana", type="FOUND")]
    posts = [event["aggregateId"] for event in events]
    compose("exec", "-T", "enrichment-worker", "python", "-c", PUBLISH, data=json.dumps(events).encode())

    def assessed():
        answers = [call("GET", f"{EXTERNAL}/{post}", "ADMIN") for post in posts]
        return [body for status, body in answers if status == 200] if all(status == 200 for status, _ in answers) else None

    (duplicate, cat, related), seconds = wait("the three posts in the moderation of Reports", assessed)
    check(f"the copy of a native report is an exact duplicate ({seconds} s)",
          duplicate["result"] == "EXACT_DUPLICATE" and duplicate["duplicateOf"]["id"] == copied, duplicate["result"])
    check("a FOUND post is related to the LOST one, not a duplicate",
          related["result"] == "RELATED" and copied in {match["id"] for match in related["matches"]}, related["matches"])
    check("nothing is published without a person, not even with high confidence",
          all(row["state"] == "PENDING" for row in (duplicate, cat, related)) and found(RUN) == {copied})
    check("automatic publication cannot be turned on", call("PUT", f"{EXTERNAL}/settings", "ADMIN", {"autoPublish": True})[0] == 409)
    for service, path in (("enrichment", "/api/enrichment/posts?limit=1"), ("deduplication", "/api/deduplication/assessments?limit=1")):
        answers = [call("GET", path)[0], call("GET", path, "USER_A", service=service)[0], call("GET", path, "ADMIN", service=service)[0]]
        check(f"only an administrator reads {service}", answers == [401, 403, 200], answers)
    check("only an administrator reads the moderation",
          [call("GET", EXTERNAL)[0], call("GET", EXTERNAL, "USER_A")[0], call("GET", EXTERNAL, "ORG")[0]] == [401, 403, 403])

    def decide(row, action, wanted=200, user="ADMIN"):
        current = expect(200, "GET", f"{EXTERNAL}/{row['postId']}", "ADMIN")
        return expect(wanted, "POST", f"{EXTERNAL}/{row['postId']}/decisions", user,
                      {"action": action, "revision": current["revision"], "note": "Prueba del candidato"})

    decide(cat, "PUBLISH", 403, "ORG")
    check("the copy only adds its source to the native report", decide(duplicate, "ADD_SOURCE")["reportId"] == copied)
    published = decide(cat, "PUBLISH")["reportId"]
    detail = expect(200, "GET", f"/api/reports/{published}")
    check("the publication shows its source and no publisher", detail["origin"]["external"] and "publisherId" not in detail)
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
    # In QA the load balancer refuses it before. Here the request reaches Reports, which only accepts the identity of Organization.
    check("Reports refuses the internal operation to a person",
          [call("POST", "/api/reports/organization-reports", user, {})[0] for user in (None, "ORG", "ADMIN")] == [401, 403, 403])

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
    check("the Scraper sends the 50 posts", (result["state"], result["stored"], result["not_sent"]) == ("COMPLETED", 50, 0), result)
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
        collection_on_demand()
        external_collection()
        external_publication()
        organization_batch_and_export()
        print("PASS: HM-58 flows of the nine services")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
