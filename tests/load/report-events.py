#!/usr/bin/env python3
"""Synthetic reports for the load of Search and Map: complete v2 events in lines `key|value`, for kafka-console-producer.

The events of the Analytics profile (load-test.mjs) do not have the text, the position and the colors. Search and Map quarantine them.
Half of the reports are in the view that map-api.js asks for. The rest is around it.
"""
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import random
import sys
import uuid

example = json.loads((Path(__file__).resolve().parents[2] / "contracts/events/reports/v2/created.json").read_text(encoding="utf-8"))
chance, now = random.Random(58), datetime.now(timezone.utc)
for index in range(int(sys.argv[1]) if len(sys.argv) > 1 else 5000):
    event, identifier = copy.deepcopy(example), str(uuid.uuid4())
    created = (now - timedelta(minutes=index)).strftime("%Y-%m-%dT%H:%M:%SZ")
    south, west, size = (-.23, -78.52, (.05, .04)) if index % 2 else (-.40, -78.60, (.40, .30))
    event.update(eventId=str(uuid.uuid4()), aggregateId=identifier, occurredAt=created)
    event["payload"]["reportId"] = identifier
    event["payload"]["report"].update(
        id=identifier, type=("LOST", "FOUND", "SIGHTED")[index % 3], species=("DOG", "CAT")[index % 2], colors=["café"], size="Mediano", ageRange="Adulto",
        description=f"Reporte sintético de carga {index}", locality=("La Carolina", "Cumbayá", "Tumbaco")[index % 3],
        latitude=round(south + chance.random() * size[0], 5), longitude=round(west + chance.random() * size[1], 5),
        createdAt=created, updatedAt=created, validUntil=(now + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    sys.stdout.buffer.write(f"{identifier}|{json.dumps(event, ensure_ascii=False)}\n".encode())
