#!/usr/bin/env python3
"""Deterministic, idempotent QA demo seed for HuellaMap reports.

Dry-run is the default. Writing requires an explicit --execute plus the QA-only
guards described in docs/qa-demo-seed.md. The seed owns its rows through the
qa_demo_seed provenance marker and never touches restored or manually created
reports.
"""

import argparse
import calendar
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib

NAMESPACE = uuid.UUID("6f4b3c3f-9d63-4e9e-9c2f-1c2a0b7b5a11")
MARKER_FIELD = "qa_demo_seed"
MARKER_ACTOR = uuid.uuid5(NAMESPACE, "actor/qa-demo-seed")
TYPES = ("LOST", "SIGHTED", "FOUND", "ADOPTION")
SPECIES = ("DOG", "CAT", "OTHER")
SEXES = ("MALE", "FEMALE", "UNKNOWN")
STATUS_CYCLE = ("PUBLISHED",) * 6 + ("CLOSED",) * 3 + ("REMOVED",)
CLOSURE_REASONS = ("REUNITED", "ADOPTED", "EXPIRED")
SIZES = ("Pequeño", "Mediano", "Grande", "Muy grande")
AGES = ("Cachorro", "Joven", "Adulto", "Senior", "Mayor")
COLORS = ("café", "negro", "blanco", "gris", "dorado", "crema", "manchado", "naranja", "atigrado", "tricolor")
DOG_BREEDS = ("Mestizo", "Labrador", "Criollo", "Golden Retriever", "Pastor Alemán", "Poodle", "Bulldog", "Husky", "Beagle", "Schnauzer")
CAT_BREEDS = ("Mestizo", "Siamés", "Persa", "Angora", "Naranja", "Atigrado")
OTHER_BREEDS = ("Conejo", "Hurón", "Loro", "Tortuga")
CENTER = (-0.181, -78.484)
PROBE_INDICES = (60, 61, 62, 63, 64, 65, 70, 71, 72, 73, 74, 75)
PROBE_DISTANCES_KM = (0.3, 0.7, 0.9, 1.5, 2.5, 4.0, 4.8, 6.0, 8.0, 9.5, 12.0, 15.0)
SECTORS = (
    ("La Carolina", -0.1807, -78.4836),
    ("Iñaquito", -0.1755, -78.4880),
    ("La Floresta", -0.1995, -78.4860),
    ("Centro Histórico", -0.2200, -78.5125),
    ("Cumbayá", -0.1930, -78.4350),
    ("Tumbaco", -0.2070, -78.3990),
    ("Quitumbe", -0.2940, -78.5560),
    ("El Condado", -0.1630, -78.5230),
    ("Calderón", -0.1050, -78.4260),
    ("Conocoto", -0.2350, -78.4700),
    ("San Rafael", -0.1830, -78.4470),
    ("Eloy Alfaro", -0.1690, -78.4740),
)
RARE_LOCALITY = "La Tola"
RARE_SECTOR = (RARE_LOCALITY, -0.2010, -78.5010)
RARE_INDICES = (7, 23, 41, 68)
IMAGE_VARIANTS = (
    (64, 64, (236, 196, 92)),
    (96, 72, (92, 172, 164)),
    (48, 48, (212, 116, 104)),
    (80, 64, (146, 132, 208)),
)
HISTORY_MONTHS = 4
HISTORY_REPORTS = HISTORY_MONTHS * 15
TOTAL_REPORTS = 100
SEED_VERSION_DEFAULT = "qa-demo-v1"


def iso(value):
    return value.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def month_start(value):
    return value.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def shift_month(value, months):
    index = value.year * 12 + value.month - 1 + months
    return value.replace(year=index // 12, month=index % 12 + 1)


def haversine_m(a_lat, a_lon, b_lat, b_lon):
    radius = 6371008.8
    d_lat = math.radians(b_lat - a_lat)
    d_lon = math.radians(b_lon - a_lon)
    h = math.sin(d_lat / 2) ** 2 + math.cos(math.radians(a_lat)) * math.cos(math.radians(b_lat)) * math.sin(d_lon / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(h))


def report_id(slug):
    return str(uuid.uuid5(NAMESPACE, "report/" + slug))


def event_id(slug, suffix):
    return str(uuid.uuid5(NAMESPACE, "event/" + slug + "/" + suffix))


def image_id(slug):
    return str(uuid.uuid5(NAMESPACE, "image/" + slug))


def user_ids():
    return [str(uuid.uuid5(NAMESPACE, "user/%02d" % index)) for index in range(12)]


def build_png(width, height, base):
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            ring = (x - width // 2) ** 2 + (y - height // 2) ** 2
            if ring < (min(width, height) // 5) ** 2:
                color = (38, 32, 28)
            elif ring < (min(width, height) // 3) ** 2:
                color = base
            elif (x // 8 + y // 8) % 2:
                color = tuple(max(0, value - 22) for value in base)
            else:
                color = base
            row.extend(color)
        rows.append(bytes(row))
    payload = zlib.compress(b"".join(rows), 9)
    signature = b"\x89PNG\r\n\x1a\n"
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return signature + _chunk(b"IHDR", header) + _chunk(b"IDAT", payload) + _chunk(b"IEND", b"")


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def probe_coordinates():
    coordinates = []
    for distance in PROBE_DISTANCES_KM:
        offset = distance / 111.32
        coordinates.append((round(CENTER[0] + offset, 5), round(CENTER[1], 5)))
    return coordinates


def probe_locality(distance):
    if distance <= 1.0:
        return "La Carolina"
    if distance <= 5.0:
        return "Iñaquito"
    if distance <= 10.0:
        return "El Condado"
    return "Calderón"


def sector_coordinates(index):
    name, lat, lon = SECTORS[index % len(SECTORS)]
    if name == RARE_LOCALITY:
        return name, round(lat, 3), round(lon, 3)
    jitter_lat = ((index * 7) % 7 - 3) * 0.0012
    jitter_lon = ((index * 11) % 7 - 3) * 0.0012
    return name, round(lat + jitter_lat, 3), round(lon + jitter_lon, 3)


def build_reports(anchor, seed_version):
    anchor_date = anchor
    anchor_dt = dt.datetime.combine(anchor_date, dt.time(0, 0), tzinfo=dt.timezone.utc)
    users = user_ids()
    probes = dict(zip(PROBE_INDICES, probe_coordinates()))
    reports = []
    for index in range(TOTAL_REPORTS):
        type_name = TYPES[(index // 25) % len(TYPES)]
        species = SPECIES[(index * 3 + index // 4) % len(SPECIES)]
        sex = SEXES[index % len(SEXES)]
        size = SIZES[(index * 5) % len(SIZES)]
        age = AGES[(index * 7) % len(AGES)]
        if species == "DOG":
            breed = DOG_BREEDS[(index * 3) % len(DOG_BREEDS)]
        elif species == "CAT":
            breed = CAT_BREEDS[(index * 5) % len(CAT_BREEDS)]
        else:
            breed = OTHER_BREEDS[(index * 2) % len(OTHER_BREEDS)]
        if index % 19 == 18:
            breed = None
        colors = [COLORS[(index + step) % len(COLORS)] for step in range(1 + index % 3)]
        if index in RARE_INDICES:
            locality, latitude, longitude = RARE_SECTOR
        elif index in probes:
            distance = PROBE_DISTANCES_KM[PROBE_INDICES.index(index)]
            locality = probe_locality(distance)
            latitude, longitude = probes[index]
        else:
            locality, latitude, longitude = sector_coordinates(index)
        if index % 17 == 16:
            latitude = None
            longitude = None
        status = STATUS_CYCLE[index % len(STATUS_CYCLE)]
        if status == "CLOSED":
            closure_reason = CLOSURE_REASONS[index % len(CLOSURE_REASONS)]
        elif status == "REMOVED":
            closure_reason = "REMOVED"
        else:
            closure_reason = None
        if index < HISTORY_REPORTS:
            month_index = index // 15
            history_month = shift_month(month_start(anchor_dt), -(HISTORY_MONTHS - month_index))
            last_day = calendar.monthrange(history_month.year, history_month.month)[1]
            day = 1 + round((index % 15) * (last_day - 1) / 14)
            created = history_month.replace(day=day, hour=8 + (index * 3) % 12, minute=(index * 7) % 60)
        else:
            position = index - HISTORY_REPORTS
            created = anchor_dt - dt.timedelta(days=40 - position, hours=(position * 3) % 12, minutes=(position * 7) % 60)
        if status == "PUBLISHED":
            if index in PROBE_INDICES:
                valid_until = anchor_dt + dt.timedelta(days=90)
            elif index < HISTORY_REPORTS and index % 3 == 0:
                expired = min(created + dt.timedelta(days=15), anchor_dt - dt.timedelta(hours=1))
                valid_until = expired if expired > created else anchor_dt + dt.timedelta(days=180)
            elif index < HISTORY_REPORTS:
                valid_until = anchor_dt + dt.timedelta(days=180)
            else:
                valid_until = anchor_dt + dt.timedelta(days=60)
            closed_at = None
            updated_at = created
        else:
            valid_until = created + dt.timedelta(days=30)
            if created < anchor_dt - dt.timedelta(days=10):
                closed_at = created + dt.timedelta(days=2 + index % 9, hours=(index * 5) % 12)
            else:
                closed_at = min(created + dt.timedelta(hours=2 + index % 8), anchor_dt - dt.timedelta(hours=1))
            if closed_at <= created:
                closed_at = created + dt.timedelta(hours=1)
            updated_at = closed_at
        slug = "%s-%03d" % (type_name.lower(), index + 1)
        description = "QA-DEMO reporte sintético %s en %s. %s %s de color %s, %s, %s." % (
            slug.upper(), locality, species.capitalize(), breed or "mestizo", colors[0],
            size.lower(), age.lower())
        if index in PROBE_INDICES:
            description = "QA-DEMO sonda de radio %.1f km al norte del centro de Quito, %s." % (
                PROBE_DISTANCES_KM[PROBE_INDICES.index(index)], locality)
        if index in (3, 44, 77):
            description += " Lleva collar turquesa."
        images = []
        if index % 2 == 0:
            width, height, color = IMAGE_VARIANTS[(index // 2) % len(IMAGE_VARIANTS)]
            data = build_png(width, height, color)
            images.append({
                "id": image_id(slug),
                "object_key": "qa-demo-seed/%s/%s.png" % (seed_version, image_id(slug)),
                "content_type": "image/png",
                "size_bytes": len(data),
                "public_display": status == "PUBLISHED" and index % 4 == 0,
                "bytes": data,
            })
        reports.append({
            "index": index,
            "slug": slug,
            "id": report_id(slug),
            "publisher_id": users[index % len(users)],
            "type": type_name,
            "species": species,
            "sex": sex,
            "size": size,
            "age": age,
            "breed": breed,
            "colors": colors,
            "description": description,
            "locality": locality,
            "latitude": latitude,
            "longitude": longitude,
            "location_accuracy_meters": None if latitude is None else 35.0 + index % 40,
            "status": status,
            "closure_reason": closure_reason,
            "created_at": created,
            "updated_at": updated_at,
            "closed_at": closed_at,
            "valid_until": valid_until,
            "version": 0 if status == "PUBLISHED" else 1,
            "images": images,
        })
    return reports


def visible(report, now):
    return report["status"] == "PUBLISHED" and report["valid_until"] > now


def event_report(report, published):
    images = []
    if published:
        images = [{"id": image["id"], "contentType": image["content_type"], "publicDisplay": True}
                  for image in report["images"] if image["public_display"]]
    value = {
        "id": report["id"],
        "type": report["type"],
        "species": report["species"],
        "sex": report["sex"],
        "size": report["size"],
        "ageRange": report["age"],
        "colors": report["colors"],
        "locality": report["locality"],
        "status": "PUBLISHED" if published else report["status"],
        "validUntil": iso(report["valid_until"]),
        "createdAt": iso(report["created_at"]),
        "updatedAt": iso(report["created_at"] if published else report["updated_at"]),
        "images": images,
    }
    if report["breed"]:
        value["breed"] = report["breed"]
    if published:
        value["description"] = report["description"]
        if report["latitude"] is not None:
            value["latitude"] = round(report["latitude"], 3)
            value["longitude"] = round(report["longitude"], 3)
    else:
        value["closedAt"] = iso(report["closed_at"])
        value["closureReason"] = report["closure_reason"]
    return value


def outbox_events(report):
    created_payload = {
        "schemaVersion": 2,
        "reportId": report["id"],
        "aggregateVersion": 0,
        "report": event_report(report, True),
    }
    events = [{
        "id": event_id(report["slug"], "created"),
        "aggregate_id": report["id"],
        "event_type": "ReportCreated",
        "payload": created_payload,
        "created_at": report["created_at"],
    }]
    if report["status"] != "PUBLISHED":
        closed_payload = {
            "schemaVersion": 2,
            "reportId": report["id"],
            "aggregateVersion": report["version"],
            "report": event_report(report, False),
            "reason": report["closure_reason"],
            "closedAt": iso(report["closed_at"]),
        }
        events.append({
            "id": event_id(report["slug"], "closed"),
            "aggregate_id": report["id"],
            "event_type": "ReportClosed",
            "payload": closed_payload,
            "created_at": report["closed_at"],
        })
    return events


def radius_distances(reports, anchor):
    now = dt.datetime.combine(anchor, dt.time(0, 0), tzinfo=dt.timezone.utc)
    distances = {}
    for report in reports:
        if report["latitude"] is None or not visible(report, now):
            continue
        distances[report["id"]] = haversine_m(CENTER[0], CENTER[1], report["latitude"], report["longitude"])
    return distances


def radius_counts(reports, anchor):
    distances = radius_distances(reports, anchor)
    return {radius: sum(1 for value in distances.values() if value <= radius) for radius in (1000, 5000, 10000)}


def analytics_expectations(reports, anchor):
    anchor_dt = dt.datetime.combine(anchor, dt.time(0, 0), tzinfo=dt.timezone.utc)
    months = [shift_month(month_start(anchor_dt), -offset) for offset in range(HISTORY_MONTHS, 0, -1)]
    month_keys = {month.strftime("%Y-%m") for month in months}
    groups = {}
    locality_groups = {}
    cohort = 0
    for report in reports:
        if report["status"] == "REMOVED" or report["created_at"] > anchor_dt:
            continue
        cohort += 1
        month = report["created_at"].strftime("%Y-%m")
        if month not in month_keys:
            continue
        key = (month, report["type"], report["species"])
        groups[key] = groups.get(key, 0) + 1
        locality_key = (month, report["locality"])
        locality_groups[locality_key] = locality_groups.get(locality_key, 0) + 1
    above = sorted((item for item in groups.items() if item[1] >= 5), key=lambda item: (-item[1], item[0]))[:3]
    below = sorted(((key, count) for key, count in locality_groups.items() if 0 < count < 5),
                   key=lambda item: (item[1], item[0]))[:3]
    localities = {}
    for report in reports:
        if report["status"] != "REMOVED":
            localities[report["locality"]] = localities.get(report["locality"], 0) + 1
    return {
        "cohort": cohort,
        "complete_months": sorted(month_keys),
        "above_k5": [{"month": key[0], "type": key[1], "species": key[2], "count": count}
                     for key, count in above],
        "below_k5": [{"month": key[0], "locality": key[1], "count": count}
                     for key, count in below],
        "small_localities": {name: count for name, count in sorted(localities.items()) if count < 5},
    }


def summary(reports, anchor):
    status = {}
    types = {}
    species = {}
    users = set()
    images = 0
    public_images = 0
    for report in reports:
        status[report["status"]] = status.get(report["status"], 0) + 1
        types[report["type"]] = types.get(report["type"], 0) + 1
        species[report["species"]] = species.get(report["species"], 0) + 1
        users.add(report["publisher_id"])
        images += len(report["images"])
        public_images += sum(1 for image in report["images"] if image["public_display"])
    distances = radius_distances(reports, anchor)
    probes = []
    for index in PROBE_INDICES:
        report = reports[index]
        probes.append({
            "id": report["id"],
            "slug": report["slug"],
            "distance_m": round(distances.get(report["id"], 0.0), 1),
            "locality": report["locality"],
        })
    events = sum(len(outbox_events(report)) for report in reports)
    anchor_dt = dt.datetime.combine(anchor, dt.time(0, 0), tzinfo=dt.timezone.utc)
    historical_months = sorted(shift_month(month_start(anchor_dt), -offset).strftime("%Y-%m")
                               for offset in range(HISTORY_MONTHS, 0, -1))
    return {
        "anchor": anchor.isoformat(),
        "reports": len(reports),
        "types": types,
        "statuses": status,
        "species": species,
        "users": len(users),
        "images": images,
        "public_images": public_images,
        "outbox_events": events,
        "radius_counts": radius_counts(reports, anchor),
        "probes": probes,
        "analytics": analytics_expectations(reports, anchor),
        "historical_months": historical_months,
    }


def sql_literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def sql_array(values):
    return "ARRAY[" + ", ".join(sql_literal(value) for value in values) + "]::text[]"


def sql_json(value):
    return sql_literal(json.dumps(value, ensure_ascii=False, separators=(",", ":"))) + "::jsonb"


def sql_timestamp(value):
    return sql_literal(iso(value)) + "::timestamptz"


def build_seed_sql(reports, seed_version):
    statements = ["BEGIN;", "SET LOCAL statement_timeout = '60s';"]
    localities = sorted({report["locality"] for report in reports})
    for name in localities:
        statements.append("INSERT INTO locality (name) VALUES (%s) ON CONFLICT (name) DO NOTHING;" % sql_literal(name))
    for report in reports:
        fields = [
            report["id"], report["publisher_id"], report["type"], report["species"], report["sex"],
            report["size"], report["age"], sql_array(report["colors"]), report["description"],
            report["latitude"], report["longitude"], report["location_accuracy_meters"], report["locality"],
            report["status"], report["closure_reason"], iso(report["valid_until"]), iso(report["created_at"]),
            iso(report["updated_at"]), report["version"], report["breed"],
        ]
        location = "NULL" if report["latitude"] is None else "ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography" % (
            sql_literal(report["longitude"]), sql_literal(report["latitude"]))
        statements.append("""
INSERT INTO reports (id, publisher_id, type, species, sex, size, age_range, colors, description,
    location, location_accuracy_meters, locality_id, status, closure_reason, valid_until, created_at,
    updated_at, version, breed)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
    (SELECT id FROM locality WHERE name = %s), %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (id) DO UPDATE SET
    publisher_id = EXCLUDED.publisher_id, type = EXCLUDED.type, species = EXCLUDED.species,
    sex = EXCLUDED.sex, size = EXCLUDED.size, age_range = EXCLUDED.age_range,
    colors = EXCLUDED.colors, description = EXCLUDED.description, location = EXCLUDED.location,
    location_accuracy_meters = EXCLUDED.location_accuracy_meters, locality_id = EXCLUDED.locality_id,
    status = EXCLUDED.status, closure_reason = EXCLUDED.closure_reason,
    valid_until = EXCLUDED.valid_until, created_at = EXCLUDED.created_at,
    updated_at = EXCLUDED.updated_at, version = EXCLUDED.version, breed = EXCLUDED.breed;""" % (
            sql_literal(fields[0]), sql_literal(fields[1]), sql_literal(fields[2]), sql_literal(fields[3]),
            sql_literal(fields[4]), sql_literal(fields[5]), sql_literal(fields[6]), fields[7],
            sql_literal(fields[8]), location, sql_literal(fields[11]), sql_literal(fields[12]),
            sql_literal(fields[13]), sql_literal(fields[14]), sql_timestamp(report["valid_until"]),
            sql_timestamp(report["created_at"]), sql_timestamp(report["updated_at"]), report["version"],
            sql_literal(fields[19])))
        for image in report["images"]:
            statements.append("""
INSERT INTO report_images (id, report_id, object_key, content_type, size_bytes, public_display, created_at)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (id) DO UPDATE SET report_id = EXCLUDED.report_id, object_key = EXCLUDED.object_key,
    content_type = EXCLUDED.content_type, size_bytes = EXCLUDED.size_bytes,
    public_display = EXCLUDED.public_display, created_at = EXCLUDED.created_at;""" % (
                sql_literal(image["id"]), sql_literal(report["id"]), sql_literal(image["object_key"]),
                sql_literal(image["content_type"]), str(image["size_bytes"]),
                sql_literal(image["public_display"]), sql_timestamp(report["created_at"])))
        for field in ("type", "species", "sex", "size", "ageRange", "colors", "description",
                      "location", "locationAccuracyMeters", "validUntil", "locality", "breed"):
            statements.append("""
INSERT INTO report_field_provenance (report_id, field_name, source, actor_id, updated_at)
VALUES (%s, %s, 'USER', %s, %s)
ON CONFLICT (report_id, field_name) DO UPDATE SET source = EXCLUDED.source,
    actor_id = EXCLUDED.actor_id, updated_at = EXCLUDED.updated_at;""" % (
                sql_literal(report["id"]), sql_literal(field), sql_literal(report["publisher_id"]),
                sql_timestamp(report["updated_at"])))
        statements.append("""
INSERT INTO report_field_provenance (report_id, field_name, source, actor_id, updated_at)
VALUES (%s, %s, 'SYSTEM', %s, %s)
ON CONFLICT (report_id, field_name) DO UPDATE SET source = EXCLUDED.source,
    actor_id = EXCLUDED.actor_id, updated_at = EXCLUDED.updated_at;""" % (
            sql_literal(report["id"]), sql_literal(MARKER_FIELD), sql_literal(str(MARKER_ACTOR)),
            sql_timestamp(report["updated_at"])))
        statements.append("""
INSERT INTO report_status_history (report_id, new_status, actor_id, created_at)
SELECT %s, 'PUBLISHED', %s, %s
WHERE NOT EXISTS (SELECT 1 FROM report_status_history
                  WHERE report_id = %s AND new_status = 'PUBLISHED' AND created_at = %s);""" % (
            sql_literal(report["id"]), sql_literal(report["publisher_id"]), sql_timestamp(report["created_at"]),
            sql_literal(report["id"]), sql_timestamp(report["created_at"])))
        if report["status"] != "PUBLISHED":
            statements.append("""
INSERT INTO report_status_history (report_id, old_status, new_status, closure_reason, note, actor_id, created_at)
SELECT %s, 'PUBLISHED', %s, %s, 'QA demo seed', %s, %s
WHERE NOT EXISTS (SELECT 1 FROM report_status_history
                  WHERE report_id = %s AND new_status = %s AND created_at = %s);""" % (
                sql_literal(report["id"]), sql_literal(report["status"]),
                sql_literal(report["closure_reason"]), sql_literal(str(MARKER_ACTOR)),
                sql_timestamp(report["closed_at"]), sql_literal(report["id"]),
                sql_literal(report["status"]), sql_timestamp(report["closed_at"])))
        for event in outbox_events(report):
            statements.append("""
INSERT INTO outbox_event (id, aggregate_id, event_type, payload, created_at, published_at, attempts,
    last_error, claimed_until)
VALUES (%s, %s, %s, %s, %s, NULL, 0, %s, 'infinity'::timestamptz)
ON CONFLICT (id) DO UPDATE SET aggregate_id = EXCLUDED.aggregate_id,
    event_type = EXCLUDED.event_type, payload = EXCLUDED.payload, created_at = EXCLUDED.created_at;""" % (
                sql_literal(event["id"]), sql_literal(event["aggregate_id"]), sql_literal(event["event_type"]),
                sql_json(event["payload"]), sql_timestamp(event["created_at"]),
                sql_literal("qa-demo-seed " + seed_version + " held; release explicitly")))
    statements.append("COMMIT;")
    return "\n".join(statements) + "\n"


def build_cleanup_sql():
    marker = sql_literal(str(MARKER_ACTOR))
    field = sql_literal(MARKER_FIELD)
    return """
BEGIN;
SET LOCAL statement_timeout = '60s';
CREATE TEMP TABLE qa_demo_seed_report ON COMMIT DROP AS
SELECT report_id FROM report_field_provenance WHERE field_name = %s AND actor_id = %s;
DELETE FROM failed_event WHERE event_id IN (
    SELECT id FROM outbox_event WHERE aggregate_id IN (SELECT report_id FROM qa_demo_seed_report));
DELETE FROM processed_event WHERE event_id IN (
    SELECT id FROM outbox_event WHERE aggregate_id IN (SELECT report_id FROM qa_demo_seed_report));
DELETE FROM reports WHERE id IN (SELECT report_id FROM qa_demo_seed_report);
COMMIT;
""" % (field, marker)


def cleanup_count_sql():
    return """
SELECT count(*) FROM report_field_provenance
WHERE field_name = %s AND actor_id = %s;""" % (sql_literal(MARKER_FIELD), sql_literal(str(MARKER_ACTOR)))


class Psql:
    def __init__(self, args):
        self.args = args

    def command(self, query):
        password = os.environ.get(self.args.db_password_env, "")
        if self.args.psql_container:
            command = ["docker", "exec", "-i"]
            if password:
                command.extend(["-e", "PGPASSWORD=" + password])
            command.extend([self.args.psql_container, "psql", "-X", "-U", self.args.db_user])
        else:
            command = [self.args.psql, "-X", "-h", self.args.db_host, "-p", str(self.args.db_port),
                       "-U", self.args.db_user]
        if query:
            command.append("-qAt")
        command.extend(["-v", "ON_ERROR_STOP=1", "-d", self.args.db_name])
        return command

    def run(self, sql, query=False):
        environment = dict(os.environ)
        environment.setdefault("PGCLIENTENCODING", "UTF8")
        password = os.environ.get(self.args.db_password_env)
        if password and not self.args.psql_container:
            environment["PGPASSWORD"] = password
        result = subprocess.run(self.command(query), input=sql, text=True, encoding="utf-8",
                                capture_output=True, env=environment, timeout=120, check=False)
        if result.returncode:
            raise SystemExit("PostgreSQL operation failed; SQL content suppressed.\n" + result.stderr[-2000:])
        return result.stdout


class Storage:
    def __init__(self, args):
        self.args = args
        self.client = None
        if args.photos != "s3":
            return
        try:
            import boto3  # type: ignore
        except ImportError:
            if not _has_aws_cli():
                raise SystemExit("Photo seeding requires boto3 or the AWS CLI.")
            return
        self.client = boto3.client("s3", endpoint_url=args.s3_endpoint or None, region_name=args.s3_region)

    def put(self, key, content):
        if self.args.photos != "s3":
            return
        if self.client is not None:
            self.client.put_object(Bucket=self.args.s3_bucket, Key=key, Body=content, ContentType="image/png")
            return
        with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as handle:
            handle.write(content)
            path = handle.name
        try:
            _aws(self.args, ["s3api", "put-object", "--bucket", self.args.s3_bucket, "--key", key,
                             "--body", path, "--content-type", "image/png"])
        finally:
            Path(path).unlink(missing_ok=True)

    def clean_prefix(self, prefix):
        if self.args.photos != "s3":
            return
        if self.client is not None:
            paginator = self.client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.args.s3_bucket, Prefix=prefix):
                keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
                if keys:
                    self.client.delete_objects(Bucket=self.args.s3_bucket, Delete={"Objects": keys})
            return
        _aws(self.args, ["s3", "rm", "s3://%s/%s" % (self.args.s3_bucket, prefix), "--recursive", "--only-show-errors"])


def _has_aws_cli():
    return any(Path(directory, "aws.exe").exists() or Path(directory, "aws").exists()
               for directory in os.environ.get("PATH", "").split(os.pathsep) if directory)


def _aws(args, command):
    base = ["aws", "--region", args.s3_region]
    if args.s3_endpoint:
        base.extend(["--endpoint-url", args.s3_endpoint])
    result = subprocess.run(base + command, capture_output=True, text=True, timeout=120, check=False)
    if result.returncode:
        raise SystemExit("S3 operation failed: " + command[0] + "; diagnostics suppressed.")


def loopback(host):
    return host in ("127.0.0.1", "::1", "localhost")


def guard(args):
    if not args.execute:
        return
    if args.environment not in ("local", "qa"):
        raise SystemExit("--environment must be local or qa.")
    if "prod" in args.db_name.lower() or "prod" in args.db_host.lower():
        raise SystemExit("Production-looking database target refused.")
    if args.environment == "local":
        if not args.psql_container and not loopback(args.db_host):
            raise SystemExit("Local execution requires a loopback database host or --psql-container.")
        if args.photos == "s3":
            if not args.s3_endpoint:
                raise SystemExit("Local S3 photo seeding requires an explicit loopback --s3-endpoint.")
            if not loopback(args.s3_endpoint.split("://")[-1].split("/")[0].split(":")[0]):
                raise SystemExit("Local execution requires a loopback S3 endpoint.")
    else:
        if not args.confirm_qa:
            raise SystemExit("QA execution requires --confirm-qa.")
        if os.environ.get("QA_DEMO_SEED_ENV") != "qa":
            raise SystemExit("QA execution requires QA_DEMO_SEED_ENV=qa.")
        if not (loopback(args.db_host) or "qa" in args.db_host.lower()):
            raise SystemExit("QA database host must contain 'qa' or be an explicit loopback tunnel.")
        if args.photos == "s3" and "qa" not in args.s3_bucket.lower():
            raise SystemExit("QA execution requires a QA-named S3 bucket.")


def manifest(reports, anchor, seed_version):
    return {
        "seedVersion": seed_version,
        "namespace": str(NAMESPACE),
        "markerActor": str(MARKER_ACTOR),
        "anchor": anchor.isoformat(),
        "center": {"latitude": CENTER[0], "longitude": CENTER[1]},
        "summary": summary(reports, anchor),
        "reports": [{
            "id": report["id"], "slug": report["slug"], "type": report["type"],
            "species": report["species"], "status": report["status"],
            "locality": report["locality"], "createdAt": iso(report["created_at"]),
            "validUntil": iso(report["valid_until"]), "publisherId": report["publisher_id"],
            "latitude": report["latitude"], "longitude": report["longitude"],
            "imageKeys": [image["object_key"] for image in report["images"]],
            "outboxEventIds": [event["id"] for event in outbox_events(report)],
        } for report in reports],
    }


def print_summary(reports, anchor, args):
    data = summary(reports, anchor)
    print("HuellaMap QA demo seed (%s)" % ("execute" if args.execute else "dry-run"))
    print("  anchor: %s" % data["anchor"])
    print("  reports: %d  types: %s" % (data["reports"], json.dumps(data["types"], sort_keys=True)))
    print("  statuses: %s" % json.dumps(data["statuses"], sort_keys=True))
    print("  species: %s  users: %d  images: %d (%d public)" % (
        json.dumps(data["species"], sort_keys=True), data["users"], data["images"], data["public_images"]))
    print("  outbox events: %d (held, published_at NULL, claimed_until infinity)" % data["outbox_events"])
    print("  radius counts at center %s: 1km=%d 5km=%d 10km=%d" % (
        (CENTER[0], CENTER[1]), data["radius_counts"][1000], data["radius_counts"][5000], data["radius_counts"][10000]))
    for probe in data["probes"]:
        print("    probe %-5s %8.1fm %-16s %s" % (probe["slug"], probe["distance_m"], probe["locality"], probe["id"]))
    print("  complete months: %s" % ", ".join(data["analytics"]["complete_months"]))
    print("  analytics above k=5:")
    for item in data["analytics"]["above_k5"]:
        print("    %s %s/%s -> %d" % (item["month"], item["type"], item["species"], item["count"]))
    print("  analytics below k=5:")
    for item in data["analytics"]["below_k5"]:
        print("    %s %s -> %d" % (item["month"], item["locality"], item["count"]))
    print("  small localities: %s" % json.dumps(data["analytics"]["small_localities"], sort_keys=True))
    print("  historical months: %s" % ", ".join(data["historical_months"]))
    if args.manifest_out:
        _write_output(args.manifest_out, json.dumps(manifest(reports, anchor, args.seed_version), ensure_ascii=False, indent=2) + "\n")
        print("  manifest: %s" % args.manifest_out)
    if args.sql_out:
        _write_output(args.sql_out, build_seed_sql(reports, args.seed_version))
        print("  SQL: %s" % args.sql_out)


def _write_output(path, content):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def parse_anchor(value):
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("anchor must be YYYY-MM-DD")


def parser():
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument("--execute", action="store_true", help="write to the database and S3 (default: dry-run)")
    value.add_argument("--cleanup", action="store_true", help="delete only reports marked by this seed")
    value.add_argument("--environment", choices=("local", "qa"), default="local")
    value.add_argument("--confirm-qa", action="store_true")
    value.add_argument("--anchor", type=parse_anchor, default=dt.datetime.now(dt.timezone.utc).date())
    value.add_argument("--seed-version", default=SEED_VERSION_DEFAULT)
    value.add_argument("--db-host", default="127.0.0.1")
    value.add_argument("--db-port", type=int, default=5432)
    value.add_argument("--db-name", default="reports")
    value.add_argument("--db-user", default="reports")
    value.add_argument("--db-password-env", default="REPORTS_DB_PASSWORD")
    value.add_argument("--psql", default="psql")
    value.add_argument("--psql-container", default="")
    value.add_argument("--photos", choices=("s3", "none"), default="s3")
    value.add_argument("--s3-endpoint", default="")
    value.add_argument("--s3-region", default=os.environ.get("AWS_REGION", "us-east-1"))
    value.add_argument("--s3-bucket", default="huellamap-reports-local")
    value.add_argument("--manifest-out", default="")
    value.add_argument("--sql-out", default="")
    return value


def main(argv=None):
    args = parser().parse_args(argv)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,60}", args.seed_version):
        raise SystemExit("--seed-version must be a lowercase slug.")
    guard(args)
    reports = build_reports(args.anchor, args.seed_version)
    if args.cleanup:
        print_summary(reports, args.anchor, args)
        if not args.execute:
            print("  cleanup: dry-run; no rows or objects were deleted.")
            return 0
        psql = Psql(args)
        count = psql.run(cleanup_count_sql(), query=True).strip()
        Storage(args).clean_prefix("qa-demo-seed/")
        psql.run(build_cleanup_sql())
        print("  cleanup: removed %s marked report rows and the qa-demo-seed S3 prefix." % count)
        return 0
    print_summary(reports, args.anchor, args)
    if not args.execute:
        return 0
    storage = Storage(args)
    for report in reports:
        for image in report["images"]:
            storage.put(image["object_key"], image["bytes"])
    Psql(args).run(build_seed_sql(reports, args.seed_version))
    print("  execute: seed committed; outbox events are held and will not publish until released explicitly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
