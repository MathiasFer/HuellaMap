# Local integration scenarios and release evidence

Owner handoff for HM-65 (#203), HM-66 (#204), HM-74 (#212) and HM-76 (#214). The commands below exercise existing suites. These are local functional rehearsals. They cannot satisfy protected Load or End-to-End evidence.

| Rehearsal | Existing entry point | What it establishes |
|---|---|---|
| External ingress and outbox | python scripts/new-service-ci.py functional scraper-service --scenario external-scraper | Synthetic posts, transaction boundaries, stable event delivery and handling of an unrouteable message. |
| Enrichment retries and DLQ | python scripts/new-service-ci.py functional enrichment-service --scenario enrichment-recovery | Real RabbitMQ retry, terminal reason and recovery from lost acknowledgements with the existing synthetic provider. |
| Assessment delivery and native feed | python scripts/new-service-ci.py functional deduplication-service --scenario deduplication-delivery | Broker-to-broker assessment, retained message identity on failure and native Kafka input. |
| Native lifecycle | python scripts/new-service-ci.py functional reports-service --scenario reports-lifecycle | Existing HM-41 producer and actual Search and Analytics consumers over Kafka. Uses Maven Wrapper and local Testcontainers. |
| Map | python scripts/new-service-ci.py functional map-service --scenario geographic-projection | Existing Map IT cases for moves, closures, ordering and quarantine. Run when PR #235 is in the reviewed tree. An absent service is an explicit error. |
| Organization batch and export | Pending HM-71 | Select tests only after its implementation and contracts are reviewable. Verify authorization, partial batch replay, idempotent results and filtered export. |

Run each Python service's unit command first in its environment to install its test dependencies. The rehearsals use local endpoints and disposable data. Preserve the fixtures and isolation of each original suite.

## HM-65 and HM-74 — Business E2E

Extend the existing Reports browser and QA integration harness. Use its authenticated report creation and cleanup rather than duplicating login or reports API helpers. Evidence must show:

- Direct publication with assisted fields, location and owner. Poll the real listing and Search, then Map and Analytics where implemented. Retain timestamps and capture browser artifacts on failure.
- External publication from a sanitized Scraper fixture through Enrichment and Deduplication to Reports. Inject a recoverable broker failure and a terminal message using the existing service fixtures and confirmed replay. Assert one persisted publication and its appearance in the real projections. This remains pending the Reports assessment consumer and publication policy. A successful assessment alone is not publication.
- Organization bulk publication and filtered export with an authorized organization identity. Check denied access using a second organization and verify safe retry and cleanup. This remains pending HM-71.
- Run the complete flows three times locally and once against the rebuilt QA environment when separately authorized. Capture business results, timestamps, scope and cleanup for the exact candidate.

[HM-73 PR #257](https://github.com/MathiasFer/HuellaMap/pull/257) records nine successful local business flows with the real services and Keycloak, including the updated Search propagation wait and Analytics comparison. Reuse that run for local functional evidence. The issue-specific repeated runs and the reconstructed QA candidate still need their own recorded evidence.

## HM-66 and HM-76 — Load and recovery

Reuse tests/load/reports-api.js and tests/load/analytics-api.js. Run against a prepared local candidate, with 50 VUs for two minutes, and export each k6 summary. Use the existing organization token for Analytics without logging it. Record the profile and measured p95 and failure rate. Keep the current promotion thresholds; the optional 500 ms Analytics stress profile is separate. Search, Map and Organization require actual route-specific test coverage before their load scope can be credited.

Reuse the reconstruction validator and the existing Kafka and projection retry cases for the recovery runbook. A protected resilience run must demonstrate continued Reports publication during a consumer outage, recovered Search and Map projections and no restored-data mismatches. Keep those claims pending until runtime evidence exists.

Use a verified localhost origin from the existing candidate stack. With BASE_URL set to that origin, run the existing scripts:

    k6 run --vus 50 --duration 2m --summary-export reports-load.json tests/load/reports-api.js
    k6 run --vus 50 --duration 2m --summary-export analytics-load.json tests/load/analytics-api.js

Supply Analytics TOKEN through the local process environment, never on the command line. Treat a missing token or an unreachable endpoint as a blocked run.

### Controlled resilience rehearsal

Run in a dedicated disposable Compose project after the functional integration owner releases the machine. Use existing report creation, query and cleanup helpers. Run one fault at a time and always restore the service in cleanup. An unavailable dependency or a missing test fixture blocks the rehearsal.

| Fault | While unavailable | After recovery |
|---|---|---|
| Search consumer stopped | Publish a synthetic report through the authenticated Reports API. Record its ID and verify the public listing. | Start Search, wait for readiness and verify the exact ID and expected report fields in Search. Record propagation time and compare the outbox before and after. |
| Map consumer stopped | Publish a synthetic report within the test viewport. Verify the same ID in Reports. | Start Map and verify the public projection contains that ID once, in the expected approximate location. Record propagation time. |
| Kafka unavailable | Use the separately prepared HM-69 outage fixture to record the queued events and confirm Reports remains writable. | Verify ordered replay per aggregate, no duplicate effects, and return to the initial backlog. |
| Restore to a fresh local stack | Use the existing reconstruction validator against the dedicated synthetic backup. | Execute the smoke subset and compare backup and restored snapshots for zero mismatches. |

Keep timestamped readiness, request and projection results and the exact candidate identity. Compare 50 VU / two-minute load runs to HM-66 using the same endpoint mix, seeded data and pacing. HM-76 requires p95 below 500 ms, failure rate below 1%, and no p95 regression above 20%, or the stricter thresholds already configured for the release. Repeat the fault cases and restore smoke in rebuilt QA only with separate runtime authorization.

The focused Map integration test passed against Kafka 3.9.0 and PostGIS. While the listener was stopped, two deliveries for the same report waited on the topic. After restart, the public API showed one report and PostgreSQL recorded one projection row.

The shared synthetic Reports database was locally dumped and restored into a temporary PostgreSQL database. The ordered row counts and checksums matched for all 503 reports and 548 outbox events. The temporary database was then removed. This checks the logical database copy. The full reconstruction smoke still requires QA evidence.

## Evidence boundary

Do not merge local rehearsal results into approved release evidence. Bind real Unit, Functional, Load and End-to-End runs to the exact merge tree, tested archives, manifest and workflow attempt. Preserve unaffected digests and existing environment approvals. Any missing flow keeps promotion of the extended scope blocked.

## Local load baseline (HM-66)

Run one k6 profile at a time against the local services. Search, Map and Organization use 50 VUs, two minutes, a one-second think time and a 500 ms p95 limit. Organization requires an audience-specific token and a disposable organization ID. Analytics retains its existing acceptance and stress profiles. Reports retains its existing gate defaults and can use environment overrides for a local baseline.

| Profile | Data and duration | Requests | p95 | HTTP failures |
|---|---|---:|---:|---:|
| Reports list | Shared synthetic stack, 20 VUs / 60 s | 40,735 | 54 ms | 0 |
| Reports list | 503 synthetic Reports rows, 50 VUs / 2 min, one-second think time | 5,900 | 50.48 ms | 0 |
| Analytics | 5,000 reports in a clean database, 50 VUs / 2 min | 5,673 | 115 ms | 0 |
| Search | 5,000 additional documents matching the search index contract, 50 VUs / 2 min | 5,914 | 38.18 ms | 0 |
| Map | 5,000 additional active PostGIS rows, 50 VUs / 2 min | 5,885 | 82.38 ms | 0 |
| Organization | 1,000 additional batch records and 1,000 export records, 50 VUs / 2 min | 5,950 | 23.23 ms | 0 |

Reports and Analytics reuse the [local baseline recorded in HM-66](https://github.com/MathiasFer/HuellaMap/issues/204). The 20 VU Reports row retains the existing gate profile. The 50 VU Reports row was measured with THINK_TIME_SECONDS=1. Map checked markers and privacy-filtered density. Organization used an audience-specific JWT from the existing local PKCE browser client. The synthetic Search documents and the Map and Organization seed rows were removed afterward. These direct service checks do not establish gateway or HTTPS performance.

## Local validation recorded

Scraper, Enrichment and Deduplication passed three selected functional cases each on disposable local dependencies. Map passed three Testcontainers cases from the isolated PR #235 snapshot at a4b7e91. The Map source did not enter the HM-58 branch. These results are scoped integration evidence, not a joint business-flow run. Reports passed its existing Kafka lifecycle integration test against locally packaged Search and Analytics (one test, zero skips).

## Candidate of nine services, local run of 2026-12-30

On the images that `candidate-images.py` built from `1db2ee7`, with `scripts/candidate-stack.sh`. One Windows computer with 7.6 GB for Docker. This is a rehearsal, not
release evidence.

**Business flows** (`tests/e2e/test_integrated_services_e2e.py`): three consecutive runs, 35 checks each, in 44, 48 and 48 seconds.

| Flow | Result |
|---|---|
| Direct | Creation, edit and closure reach Search and Map. Another account cannot edit |
| External collection | Three posts cross Scraper, Enrichment, Deduplication and Reports. With the test model, all wait for a person |
| External publication | Exact duplicate, related case, source added, publication and withdrawal by an administrator. It starts from valid `post.enriched` events |
| Organization | Approval, 40 rows with 2 wrong ones, safe repetition, filtered export and refusals |

**Selection:** a second candidate, from the tree with HM-70, built only `scraper-service`. The other eight services kept the same archive and image digest.

**Load** (`tests/load/new-services.sh`), with 5000 complete reports:

| Profile | Requests | p95 | Failures |
|---|---:|---:|---:|
| Search, 50 VUs / 2 min | 5,867 | 40 ms | 0 |
| Map, 50 VUs / 2 min | 5,917 | 48 ms | 0 |
| Organization, 50 VUs / 2 min, a new organization without batches | 5,950 | 25 ms | 0 |
| 50 posts from the Scraper to their assessment | | 13.8 s in total | 0 dead letters |

The existing load of Identity, Reports and Analytics and the browser flows were not repeated on this stack. They run in the same workflow.
