# HM-61 Map Service

Map answers "what is reported around here?". It keeps a small geographic projection of the
published reports in PostGIS, fed by Reports events, and serves the **Mapa** section of the web,
Android and Windows clients. Reports stays the source of truth.

| Question | Service |
| --- | --- |
| What is in this visible area, and where is it concentrated? | **Map** |
| Which reports match this text, breed or colour, or are within a radius? | Search |
| How many reports were there each month, and how were they resolved? | Analytics |

Map has no text search, no radius query, no history and no resolution statistics.

## API

Public, read only, no session needed. A token, if sent, must be valid. OpenAPI: `/v3/api-docs`.

| Route | Answer |
| --- | --- |
| `GET /api/map/reports` | Markers, places with several reports, and clusters |
| `GET /api/map/density` | Heatmap cells and the five areas with most active reports |

Both take `west`, `south`, `east`, `north`, `zoom` (0 to 19) and optional `type`, `species`
(repeatable), `publishedFrom` and `publishedTo`. Errors are problem details with a `code`.

- **Only active reports.** The dates select, among the reports that are active *now*, those published
  on those days (Ecuador time, both included). They never bring back a closed, withdrawn or expired
  report, and they are not the date of the incident. The answer states it (`basis: ACTIVE_REPORTS`).
- **Whole cells.** The area is extended to the cells of a fixed grid. Groups do not jump while the map
  is dragged, and nobody can isolate a smaller area by moving the viewport.
- **Groups.** `count: 1` is a report. Several reports in one approximate location list up to 20 of
  them in `reports`. Otherwise the group has `bounds` to zoom into.

## Privacy

- Stored per report: id, version, type, species, locality, publication and expiry time, and the
  approximate point. Descriptions, photos, breeds, publishers and actors are never read.
- Coordinates keep the public precision of Reports (three decimals, about 110 m). Map rounds them
  again, so a change elsewhere cannot make them more precise here.
- Density cells measure at least 500 m on the ground at any zoom and latitude. Cells and areas with
  fewer than five reports are withheld; the service does not start with a lower minimum.
- Marker clusters show any number of reports, because each of those reports is already public on its
  own with the same location.
- Closed and withdrawn reports are reduced to id and version at once. Expired reports disappear from
  the answers when they expire and are erased within about a minute.
- Rejected events are recorded by position, reason, size and hash. Their content is never kept.

## Events

Consumer group `map-service` on `reports.events`, with the contract in `contracts/events/reports`.

- An event applies only if its report version is higher than the stored one. Duplicates, old events and
  replays change nothing, so no table of processed events is needed.
- Schema 1 events have no location; only their closures are used.
- **Backfill.** The existing Reports backfill (`ReportSnapshot`) fills or repairs the projection in any
  order. It is also how a quarantined report is recovered. Reports needs no change.
- **Imported reports.** Once Reports publishes them as ordinary events they appear like native ones.
  Unknown fields are ignored.
- Reports without a public location are stored and never drawn.

A database failure pauses the partition without losing the event; the map keeps answering.
`/actuator/health/consumer` shows the state of the consumer.

## Cache

Answers are reused from memory for up to 10 s and dropped on every applied event. The cache is bounded by
number of items (50,000). There is no Redis: one instance does not need it. With several instances, an
answer can be up to 10 s old in those that did not consume the event.

Clients ask again every 15 s while the page is visible, and receive an empty `304` if nothing changed.

## Deferred

| Subject | Why | What is needed |
| --- | --- | --- |
| **Location confidence** | Report events carry no accuracy or confidence; Reports excludes it on purpose. Only reports without a location are left out. | A versioned field in the Reports contract, then exclusion below an agreed threshold. |
| **Source filter** | Events carry no reliable provenance. The column and the query exist, the value is always null and `source` is rejected with `SOURCE_UNAVAILABLE`. | Provenance in Reports events (its strict consumers must accept it first), reading it in the translator, a backfill, then `MAP_SOURCE_FILTER_ENABLED=true` and the control in the web. |
| **Push updates** | The HTTP API gateway does not carry WebSocket or SSE. | Decided in [ADR 0011](adr/0011-map-push-channel.md). Not implemented. |

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `MAP_DB_URL`, `MAP_DB_USER`, `MAP_DB_PASSWORD` | local values | Own PostgreSQL database with PostGIS |
| `KAFKA_BOOTSTRAP_SERVERS`, `REPORTS_KAFKA_TOPIC`, `MAP_CONSUMER_GROUP` | `localhost:9092`, `reports.events`, `map-service` | Event source |
| `MAP_CONSUMER_ENABLED` | `false` | Consumes events |
| `MAP_CACHE_LIFETIME`, `MAP_CACHE_MAXIMUM_ITEMS` | `10s`, `50000` | Cache bounds |
| `MAP_SOURCE_FILTER_ENABLED` | `false` | See *Deferred* |
| `OIDC_ISSUER_URI`, `OIDC_JWKS_URI`, `OIDC_AUDIENCES` | local Keycloak | Validation of optional tokens |
| `API_CORS_ORIGINS` | empty | Explicit HTTPS origins, for native clients that use another origin |

Clients: `VITE_MAP_API_BASE_URL` (web and Android) and `mapBaseUrl` (Windows). Empty means same origin.

The migration runs `CREATE EXTENSION IF NOT EXISTS postgis`. On RDS the extension must be created
beforehand with the administrator role, as for Reports.

## Run and test

```sh
# Service with its own database and Kafka, on http://127.0.0.1:8486
docker compose -f services/map-service/compose.yaml up -d --build --wait

# With the whole local platform
docker compose --profile map up -d --build --wait

# Unit and integration tests (Docker needed), and the browser test
node services/map-service/scripts/maven.mjs test
npm --prefix frontend run build && python tests/e2e/test_map_browser.py
```

Without the `map` profile, the Mapa section of the local web client shows an error with a retry button.

## Pending outside HM-61

- HM-58: build and tests of this service in CI.
- HM-68: database, task, Kafka access and gateway route in QA. Until then the section says it is not
  available and links to the report list.

## Not verified yet

None of these is done. They stay open in the issues shown.

- [ ] **End to end with the whole platform:** a report created in Reports reaches the map, and leaves it when
  it is closed. Until now the service was checked with real Kafka and PostGIS, using the canonical contract
  events and synthetic events (#199).
- [ ] **Spanish interface test** (`tests/e2e/test_ui_spanish_browser.py`), which needs Keycloak and the whole
  platform (#199).
- [ ] **Android APK and Windows EXE:** generate them and check the Mapa section in both. Only their
  configuration was changed and tested (#211).
- [ ] **AWS QA:** PostGIS extension, database, task, Kafka access, gateway route and smoke tests (#206).
- [ ] **CI:** the tests of this service do not run there until #196.
