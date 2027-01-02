"""Every route of the new services in the HTTP API must have a request in the collection, and a protected one must be refused without a session."""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parents[1] / "infrastructure/terraform/modules/reports-http-api"


def routes(module=MODULE):
    """{route: is it protected}"""
    text = (module / "integration.tf").read_text(encoding="utf-8").replace("${local.organization}", "/api/organizations")
    listed = text.split("integration_routes = {", 1)[1].split("\n  }\n", 1)[0]
    found = {route: True for route in re.findall(r'"((?:GET|POST|PUT|PATCH|DELETE) /[^"]+)"', listed)}
    paths = re.search(r"map = toset\(\[([^\]]+)\]", (module / "projections.tf").read_text(encoding="utf-8")).group(1)
    return found | {f"GET {path}": False for path in re.findall(r'"([^"]+)"', paths)}


def missing(known, collection):
    sent = [(item["request"]["method"] + " " + re.sub(r"^\{\{\w+\}\}|\?.*$", "", item["request"]["url"]), item["request"]["auth"]["type"],
             " ".join(item["event"][0]["script"]["exec"])) for folder in collection["item"] for item in folder["item"]]

    def owner(request):
        """The gateway prefers an exact route to one with a variable."""
        fits = [route for route in known if re.fullmatch(re.sub(r"\{\w+\}", "[^/]+", route), request)]
        return min(fits, key=lambda route: route.count("{"), default=None)
    covered = {(owner(request), auth == "noauth" and "status(401)" in test) for request, auth, test in sent}
    return sorted(route for route, protected in known.items()
                  if (route, True) not in covered and (protected or (route, False) not in covered))


if __name__ == "__main__":
    known = routes()
    absent = missing(known, json.loads((HERE / "huellamap.postman_collection.json").read_text(encoding="utf-8")))
    print(f"{len(known) - len(absent)} of {len(known)} routes of the new services are covered", *absent, sep="\n  ")
    sys.exit(bool(absent or len(known) < 35))
