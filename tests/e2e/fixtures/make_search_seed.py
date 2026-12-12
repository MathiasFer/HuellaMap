"""Generates tests/e2e/fixtures/search-seed.json deterministically (synthetic data only).

The same reports feed the mocked browser test and, as canonical ReportCreated v2 events, a real
Search Service. Expected counts are derived from the data, not written by hand.
"""
import json
import math
import uuid
from pathlib import Path

NAMESPACE = uuid.UUID("5e1f0a3c-0b50-4c6e-9d50-000000000050")
CENTER = {"latitude": -0.18, "longitude": -78.47}
TYPES = ["LOST", "FOUND", "SIGHTED", "ADOPTION"]
SPECIES = ["DOG", "CAT", "DOG", "OTHER"]
SEXES = ["MALE", "FEMALE", "UNKNOWN"]
LOCALITIES = ["Quito", "Cumbayá", "Conocoto", "Tumbaco"]
COLORS = [["café"], ["negro", "blanco"], ["gris"], ["blanco"]]
TEXT_TOKEN = "turquesa"


def distance_m(a_lat, a_lng, b_lat, b_lng):
    rad = math.radians
    d_lat, d_lng = rad(b_lat - a_lat), rad(b_lng - a_lng)
    h = math.sin(d_lat / 2) ** 2 + math.cos(rad(a_lat)) * math.cos(rad(b_lat)) * math.sin(d_lng / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def build():
    reports = []
    for index in range(24):
        located = index % 6 != 5  # every sixth report has no public coordinates
        offset = 0.004 * (index + 1)  # ~0.45 km steps north-east of the centre
        description = f"Mascota de prueba sintética número {index + 1}"
        if index in (3, 17):
            description += f", lleva collar {TEXT_TOKEN}"
        reports.append({
            "id": str(uuid.uuid5(NAMESPACE, f"report-{index}")),
            "type": TYPES[index % 4],
            "species": SPECIES[index % 4],
            "sex": SEXES[index % 3],
            "size": "Mediano",
            "ageRange": "Adulto",
            "breed": "Mestizo",
            "colors": COLORS[index % 4],
            "description": description,
            "locality": LOCALITIES[index % 4],
            "latitude": round(CENTER["latitude"] + offset * 0.7, 3) if located else None,
            "longitude": round(CENTER["longitude"] + offset * 0.7, 3) if located else None,
            "status": "PUBLISHED",
            "validUntil": "2099-12-31T23:59:59Z",
            "createdAt": f"2026-12-{(index % 9) + 1:02d}T{10 + index % 10:02d}:00:00Z",
            "updatedAt": f"2026-12-{(index % 9) + 1:02d}T{10 + index % 10:02d}:00:00Z",
            "images": [],
        })
    within = [r for r in reports if r["latitude"] is not None
              and distance_m(CENTER["latitude"], CENTER["longitude"], r["latitude"], r["longitude"]) <= 2000]
    nearest = min(within, key=lambda r: distance_m(CENTER["latitude"], CENTER["longitude"], r["latitude"], r["longitude"]))
    return {
        "center": CENTER,
        "text_query": TEXT_TOKEN,
        "expected": {
            "text": sum(TEXT_TOKEN in r["description"] for r in reports),
            "lost_dogs": sum(r["type"] == "LOST" and r["species"] == "DOG" for r in reports),
            "within_2km": len(within),
            "nearest_description": nearest["description"],
        },
        "reports": reports,
    }


if __name__ == "__main__":
    target = Path(__file__).with_name("search-seed.json")
    target.write_text(json.dumps(build(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {target}")
