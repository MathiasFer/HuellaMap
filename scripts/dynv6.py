"""CNAME records of the public name in dynv6. Only the names that it receives are created or changed.

API: https://dynv6.github.io/api-spec/. The token is created at https://dynv6.com/keys/ and can be limited to one zone.
"""
import json
import time
import urllib.error
import urllib.request

API = "https://dynv6.com/api/v2"
ATTEMPTS, PAUSE = 4, 15


class Unreachable(SystemExit):
    """The network failed, or dynv6 did not answer in time. An answer of dynv6 that refuses something is never this."""


def call(token, method, path, body=None):
    request = urllib.request.Request(API + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                                              "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise SystemExit(f"dynv6 answered {error.code} to {method} {path}") from None
    except OSError as error:
        raise Unreachable(f"dynv6 is not reachable: {type(error).__name__}") from None


def zone_of(token, name):
    """The zone is the longest parent of the name that belongs to the account of the token."""
    # One request for all of them. Asking for each parent by its name stopped "up": dynv6 did not answer in 30 seconds for a name that is
    # not a zone (2026-12-31).
    zones = {zone["name"].rstrip(".").lower(): zone for zone in call(token, "GET", "/zones") or []}
    labels = name.split(".")
    for start in range(len(labels) - 1):
        if zone := zones.get(".".join(labels[start:])):
            return zone
    raise SystemExit(f"The dynv6 token cannot edit the zone of {name}")


def publish(token, records):
    """records: {name: target}. Returns the names that changed. A short cut of the network stopped "up" (2027-01-01), so it tries again,
    from the beginning: it reads every record before it writes, and a change that arrived before the cut is not sent twice."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return publish_once(token, records)
        except Unreachable as error:
            if attempt == ATTEMPTS:
                raise
            print(f"{error}. Attempt {attempt} of {ATTEMPTS}", flush=True)
            time.sleep(PAUSE)


def publish_once(token, records):
    changed = []
    for name, target in records.items():
        # Without the final dot dynv6 would add the zone to the target.
        name, target = name.rstrip(".").lower(), target.rstrip(".").lower() + "."
        zone = zone_of(token, name)
        label = name.removesuffix(zone["name"]).rstrip(".")
        path = f"/zones/{zone['id']}/records"
        found = [row for row in call(token, "GET", path) or [] if row["name"].rstrip(".").lower() in (label, name)]
        # A CNAME cannot live next to another record, and a record of another type was not created by this tool.
        if not label or len(found) > 1 or any(row["type"] != "CNAME" for row in found):
            raise SystemExit(f"{name} has other records in dynv6. Review them by hand")
        if not found:
            answer = call(token, "POST", path, {"type": "CNAME", "name": label, "data": target})
        elif found[0]["data"].lower() != target:
            answer = call(token, "PATCH", f"{path}/{found[0]['id']}", {"data": target})
        else:
            continue
        if answer is None:
            raise SystemExit(f"dynv6 did not accept the record {name}")
        changed.append(name)
    return changed
