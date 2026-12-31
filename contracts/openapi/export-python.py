
from pathlib import Path
import importlib
import json
import sys

ROOT = Path(__file__).resolve().parent
SERVICES = {
    "scraper-service": ("huellamap_scraper.adapters.api", "reports-service"),
    "enrichment-service": ("enrichment.api", "enrichment-service"),
    "deduplication-service": ("dedup.api", "deduplication-service"),
}

def export(name):
    module, audience = SERVICES[name]
    sys.path.insert(0, str(ROOT.parents[1] / "services" / name / "src"))
    document = importlib.import_module(module).app.openapi()
    for path, methods in document["paths"].items():
        for operation in methods.values():
            operation.setdefault("security", [])
            responses = operation["responses"]
            if path == "/health/live":
                responses["200"]["content"]["application/json"]["example"] = {"status": "UP"}
            else:
                responses.setdefault("503", {"description": "Service or a required dependency is unavailable."})
            if operation.get("security"):
                responses.setdefault("401", {"description": "Missing or invalid access token."})
                responses.setdefault("403", {"description": "The authenticated principal lacks the ADMIN realm role."})
                if "{" in path:
                    responses.setdefault("404", {"description": "The requested record was not found."})
    if audience:
        scheme = document["components"]["securitySchemes"]["HTTPBearer"]
        scheme.update(bearerFormat="JWT", description=f"Keycloak access token with the {audience} audience and ADMIN realm role.")
    document["servers"] = [{"url": {"scraper-service": "http://127.0.0.1:8099",
                                    "enrichment-service": "http://127.0.0.1:8100",
                                    "deduplication-service": "http://127.0.0.1:8101"}[name]}]
    (ROOT / f"{name}.json").write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in SERVICES:
        raise SystemExit("Select scraper-service, enrichment-service or deduplication-service")
    export(sys.argv[1])
