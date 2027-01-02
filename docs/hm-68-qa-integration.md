# New services in the ephemeral QA (HM-68)

Map, Organization, Scraper, Enrichment and Deduplication join the existing QA stacks. Everything is **off by default**: without the new
inputs, QA is the same as before. PROD refuses these services.

**Evidence:** This document describes the original implementation and local rehearsal. The nine-service QA runtime was subsequently deployed and sealed in [session 2B](qa-migration-session-2.md#result-of-session-2b). See the [current deployment diagram](qa-nine-service-architecture.md) and [acceptance matrix](final-acceptance.md#outstanding-evidence-matrix) for what still needs evidence.

## Where everything runs

| Service | Runs as | Data | Route |
|---|---|---|---|
| Map | One more projection, next to Search and Analytics | Database `map` in the existing RDS, with PostGIS. Reads Kafka | Public `GET /api/map/reports` and `/api/map/density` |
| Organization | ECS service | Database `organizations` in the existing RDS. `batches/` and `exports/` in the private photo bucket | `/api/organizations`, one route per operation, with a token |
| Scraper | One task: worker and API. It only collects when an administrator asks for it | Database `scraper` in the existing RDS. Writes `raw-posts/` | `GET /api/scraper/status` and `POST /api/scraper/collections`, only `ADMIN` |
| Enrichment | One task: worker and API | MongoDB in the data host | `GET /api/enrichment/posts`, only `ADMIN` |
| Deduplication | One task: posts, reports and API | Supabase with pgvector. Reads Kafka | `GET /api/deduplication/assessments`, only `ADMIN` |
| Reports | Existing task, with `external_reports` on | Its existing database | `/api/reports/admin/external-posts`, only `ADMIN` |
| Image Lambda | Optional, off | `incoming/` to `raw-posts/` | None |

RabbitMQ, MongoDB and the MQTT broker run on the existing data host, and their data is in its existing volume. No new RDS, load balancer, API or host is created.

- **Passwords:** each service has its own login in RDS, RabbitMQ and MongoDB. In RabbitMQ it only reads its queue, and it cannot create or delete anything.
- **Private traffic:** RDS, Kafka, RabbitMQ, MongoDB and Supabase use TLS with a verified certificate. A security group rule exists only for each pair that talks.
- **Calls between services:** a second listener (8081) of the private load balancer, with only the operations that Organization and Deduplication
  use. This hop is HTTP inside the VPC, like the existing one from the gateway to the tasks. The public load balancer still hides
  `/api/reports/organization-reports`.
- **S3 without a role in the tasks:** the data host asks for a one-hour session of `LabRole`, limited to the files and actions of one service. A task
  gets its own with its client certificate, through a small container that only that task can reach.
- **Automatic publication** of external posts is fixed to `false` in Terraform. There is no input to change it.
- **Queue names** come from `infrastructure/rabbitmq/topology.py` (HM-53), with `qa` as prefix. They are still provisional there.

## MongoDB: why the data host

| Option | Cost | Result |
|---|---|---|
| **Container in the data host** | None: the host already runs | Chosen. Same private network, TLS and snapshot as Kafka. It stops with QA |
| Atlas M0 | Free, 512 MB | Rejected: a second external account, and a task has another public address in each run, so its access list would have to be open |
| Amazon DocumentDB | About USD 0.08 per hour for the smallest instance (2022 price), plus storage | Rejected: more cost, another managed service, and Enrichment was not tested with it |

Limit: 640 MB of memory. RabbitMQ has 512 MB. In local tests they used about 310 and 175 MB. MQTT and its monitor have limits of 40 and 16 MB and used about 2 MB each. See
[the memory of the data host](#memory-of-the-data-host).

## Cost

Prices of us-east-1: Fargate USD 0.04048 per vCPU and 0.004445 per GB each hour, and USD 0.005 per public address.

| Task | Size | USD per hour |
|---|---|---|
| Map | 0.5 vCPU, 2 GB | 0.034 |
| Organization | 0.5 vCPU, 2 GB | 0.034 |
| Enrichment | 0.5 vCPU, 1 GB | 0.030 |
| Deduplication | 1 vCPU, 3 GB | 0.059 |
| Scraper | 1 vCPU, 3 GB | 0.059 |
| **Added while QA is up** | | **0.22** |

A session of four hours adds about USD 0.86. While QA is down, only the new images cost money: the scraper image is 3.8 GB and the
Deduplication one 1.1 GB before compression, at USD 0.10 per GB each month. Logs, transfer and the calls to external models are not included.

### Complete QA

An estimate from the Terraform sizes, not a bill. Fargate as above.

| Part | Calculation | USD per hour |
|---|---|---|
| Data host | `t3.large` | 0.083 |
| Storage broker | 2 `t3.medium` | 0.083 |
| Load balancers | 2 application and 1 network, 0.0225 each, without usage units | 0.068 |
| RDS | `db.t4g.micro`, about half of the `db.t4g.small` of [ADR 0010](adr/0010-amazon-rds-postgresql.md) | 0.016 |
| Identity, Reports, Search, Analytics and web | Fargate | 0.154 |
| Public addresses and root disks | At most 10 addresses, 3 disks of 30 GB | 0.060 |
| **The four services and the web** | | **0.46** |
| The five new services | Table above | 0.16 to 0.22 |
| Database bastion, only if it is on | `t3.micro` and two endpoints | 0.030 |
| **Everything** | | **0.63 to 0.72** |

- **A session of four hours: USD 2.50 to 2.90.** Creating and destroying QA takes part of that time. The earlier sessions, without the new services, were estimated
  between USD 1.1 and 1.8 for about three hours, which agrees.
- **QA down:** about USD 0.30 per day, estimated in HM-57. The archives of the five new images are 1.7 GB, so they add about USD 0.17 per month.
- **Two sessions**, as the rebuild criteria need, are USD 5.00 to 5.80. That does not fit in the last known balance with its emergency reserve of USD 1.50.
- Not included: usage units of the load balancers, logs, transfer, requests, and the calls to external models.

Sources: [EC2 T3](https://aws.amazon.com/ec2/instance-types/t3/), [load balancers](https://aws.amazon.com/elasticloadbalancing/pricing/),
[PrivateLink](https://aws.amazon.com/privatelink/pricing/), [Fargate](https://aws.amazon.com/fargate/pricing/), [public addresses](https://aws.amazon.com/vpc/pricing/).
Read them again before a deployment.

### Memory of the data host

| Container | Limit (MB) |
|---|---|
| Elasticsearch, heap of 1536 | 3072 |
| Kafka, heap of 1024 | 1536 |
| n8n | 768 |
| MongoDB | 640 |
| RabbitMQ | 512 |
| Proxy, MQTT and its monitor | 120 |
| **Total** | **6648 of 8192** |

If every container reaches its limit, 1.5 GB is left for the system, Docker and the file cache that Kafka and Elasticsearch use. **It fits, with little margin.** Start with
`t3.large` and measure `free -m` and `docker stats` with all the services working. If less than 500 MB is available or a container is stopped for memory, use `t3.xlarge`: 16 GB and
about USD 0.083 more per hour. Do not lower the limits without a measurement.

The last known budget was about USD 43 of 50 used. **It must be read again before any deployment**, and the emergency reserve stays untouched.

## Limits of AWS Academy

| Limit | Effect |
|---|---|
| No new roles, only `LabRole` | The tasks have no role. So no service can start the task of another one, and the worker of the Scraper waits for requests. The Lambda is optional and uses `LabRole`, which is broader than it needs |
| `LabRole` must trust `lambda.amazonaws.com` | **Not verified.** Without it, the Lambda stays off |
| `LabRole` must be able to assume itself, for the limited S3 sessions | The storage broker of Reports already does it in QA. Here a different host uses it |
| Low Lambda concurrency | No concurrency is reserved |
| No NAT gateway | The tasks use public subnets with a public address and no inbound rule from the internet, like the current ones |
| Session of four hours | `up` takes longer. The current target is 45 minutes and the new time is unknown |

## Before the first deployment

1. HM-58: the sealed release must contain the five images. Today the QA workflows only accept four services and the web. `clean_account.py` refuses to continue
   without them. The candidate does not build the image of the Lambda.
2. Store these SecureString parameters under `/huellamap/qa/`, with `scripts/provision-integration-secrets.ps1` ([steps](qa-migration-session-2.md#1-secrets-on-the-computer-of-the-owner)). Nobody can generate them, and `up` stops before it creates anything if one is missing:

   | Parameter | Content |
   |---|---|
   | `deduplication/url` | Transaction pooler of Supabase, port 6543 |
   | `deduplication/migration-url` | **Session pooler**, port 5432. The direct connection needs IPv6, which the tasks do not have |
   | `deduplication/database-ca-pem` | Public certificate of the Supabase project |
   | `scraper/session`, `scraper/sources` | Session file and list of authorized sources |
   | `enrichment/groq-api-key` | Optional. Without it Enrichment uses `local-rules` |

   Both addresses must end with `?sslmode=verify-full&sslrootcert=/tmp/database-ca.pem`. The task refuses any other mode. A standard parameter holds 4 KB, so a longer
   session file needs the advanced type.
3. With an open lab session and only reading: check that `LabRole` trusts the services of the table above.

## Turn on and off

Only while QA is down, because the databases, the data host and the registries come before the services:

```
python scripts/clean_account.py integration --environment qa --account <id> --set map=on --set organization=on
python scripts/clean_account.py up --environment qa --account <id>
python scripts/clean_account.py events --environment qa --account <id> --set outbox=on --set map_consumer=on
```

- The Scraper has no schedule and no start date to configure: see [collection on demand](#collection-on-demand).
- `external_reports` and `organization_batches` are events too. Turn each one on after its service works.
- Suggested order: Map, Organization, Enrichment and Deduplication, and the scraper last.

## Collection on demand

An administrator opens **Administración, Recolección** and presses the button. The API stores the request in PostgreSQL, and the worker takes it in a few seconds.

- **Idle:** the worker only asks its database for a request every five seconds. It does not open the browser or the source until an administrator asks. It can still send events
  that an earlier collection left waiting.
- **Interval:** each source continues from its last complete reading, less 15 minutes for the posts that appear late. `integration --scraper-overlap <minutes>` changes it, from 0 to
  720. It never reads more than 36 hours back, or before 2026-12-28 00:00 in Ecuador. These two limits are in the code, not in the configuration.
- **A gap:** if nobody collects for more than 36 hours, the older part is lost. The page says so.
- **Failures:** a source that was not read completely keeps its interval pending. An expired session stops the whole collection, because insisting can block the account.
- **One at a time:** a unique index allows one active request, and a lock allows one worker. A request that nobody takes in ten minutes ends as interrupted.
- **Restoration:** the coverage and the history are in the database `scraper`, so they are in every backup. A collection that was cut appears as interrupted and is not
  repeated by itself.
- **Token:** the API accepts the token of Reports with the role `ADMIN`, like the moderation of the external posts, so Keycloak does not change.
- Nothing is published by itself. The posts still wait for a person.
- **Not known yet:** whether the date of a post that a moderator approves is the one of the approval or the one of its creation. If it is the creation, a post approved more than
  15 minutes later is not found. Session 2B checks it.

### Future alternative: collect on a local computer

**Not implemented, and not a way around the platform.** On 2026-12-31 Facebook showed a security warning and ended the session. Changing the computer to avoid that control is not
acceptable. This alternative is valid only with an authorized source: a permission of the platform, or an export that the administrators of a group provide.

1. The worker runs on the computer of an administrator, with the same code, the 36 hours, the checkpoints and the two privacy layers. The session and the raw data never leave it.
2. It sends only sanitized posts, over HTTPS, to a new endpoint of the Scraper in QA. The `ADMIN` signs in with Keycloak, with Authorization Code and PKCE, and a token of a few minutes. No password or key is stored.
3. The endpoint validates `scraper/v1`, sanitizes again, limits the size, and stores and publishes as today, with the same outbox. The same `postId` is not stored twice.
4. RabbitMQ, PostgreSQL and MQTT stay private. The endpoint reports the telemetry of the run.
5. Enrichment, Deduplication and the moderation do not change, and automatic publication stays off.

It needs its own issue, a threat review and the approval of the owner. Until then, sanitized historical posts are enough to validate the rest of the flow.

## Scraper telemetry

HM-70. While it collects, the Scraper sends its state and a heartbeat every 30 seconds over MQTT ([messages](../contracts/events/scraper-telemetry/README.md)). They only
have counts and dates. The broker and a monitor are two small containers of the data host, on the private port 8883 with TLS. No route leads to them.

- **Permissions:** the Scraper can only publish its telemetry, and the monitor can only read it. Nobody enters without a password.
- **Last state:** `docker exec huellamap-mqtt-monitor cat /tmp/run`, in a Session Manager session of the data host.
- **Alert:** if an open run sends nothing for 120 seconds, the monitor writes `SCRAPER_HEARTBEAT_ALERT` in its log, and `SCRAPER_HEARTBEAT_RECOVERED` when it returns or
  ends. `HEARTBEAT_LIMIT_SECONDS` changes the time. Between collections there is no alert, because the last state is `FINISHED`.
- **Limit:** the alert is only a log line of the host. Nobody receives a message, like the alert of the outbox (HM-69).
- **Rebuild:** the passwords and the certificate stay in the volume. The broker keeps no messages, so the worker sends the last state again when it starts, from the
  history in PostgreSQL, with its original date.
- A broker that fails never stops a collection.

## Backup, reconstruction and rollback

| Data | Backup | After `up` |
|---|---|---|
| `map`, `organizations`, `scraper` | RDS snapshot and encrypted dump, like the other databases | Compared row by row |
| MongoDB, RabbitMQ, and the passwords of both and of MQTT | Snapshot of the data volume | The same users and passwords. Tested locally |
| `raw-posts/`, `batches/`, `exports/` | Photo backup | They stay in the bucket |
| `incoming/`, `platform/` | **Not saved**: originals with metadata that expire in one day, and files that Terraform writes again | |
| Supabase | **Not covered by `down`**. It is outside AWS, so a teardown does not touch it. See below | Nothing to restore |

### Supabase

The free plan has no automatic backups and pauses a project after about 7 days with little activity. `scripts/supabase-backup.py` saves the schema `dedup` in the
encrypted format of the other backups (gpg, AES-256, the same passphrase). It needs Docker and gpg.

```bash
export DEDUP_BACKUP_CA=<CA file of Supabase>
read -rs DEDUP_BACKUP_URL && export DEDUP_BACKUP_URL       # session pooler or direct address, port 5432, without options
python3 scripts/supabase-backup.py backup  <new folder>
python3 scripts/supabase-backup.py verify  <folder>
python3 scripts/supabase-backup.py restore <folder>        # with the address of a project without the schema dedup
```

1. **When:** before a migration, before `down`, and before the project may be paused.
2. Stop Deduplication first (`desired_count` 0, or QA already down). The backup is refused if the data changes meanwhile.
3. **Restore** only in a project without the schema. It is one transaction, and then it compares the rows and the hash of each table and checks that the HTTP API of
   Supabase cannot read the schema. Afterwards point the secret of the database to the new project and start Deduplication: its migration finds the schema up to date.
4. If the passphrase is lost, the reports can be built again from Kafka and the backfill. The imported posts need their messages.

The photos are not in Supabase: the photo backup has them. **Tested** by `tests/cicd/test-supabase-backup.sh` with PostgreSQL 17, pgvector and the roles of Supabase.
**Not tested** with the real project.

**Rollback of a service:** `down`, `integration --set <service>=off`, `up`. Its database, files and registry stay, and turning it on again uses them. The previous
services do not depend on the new ones. **Rollback of an image:** the sealed release decides it, as before.

`down` and `contain` stop the Scraper before the other services, so no collection starts during a teardown. One that is running ends as interrupted, and its interval stays
pending. A request that nobody took expires, also after a restoration.

## Tests

| Test | Checks |
|---|---|
| `terraform test` in `clean-platform` and `clean-persistent` | Resources, permissions, and that each service is independent |
| `tests/cicd/test-clean-account.py` | Turn on, backup, reconstruction and turn off, and the generated inputs with the real Terraform |
| `tests/cicd/test-data-messaging.sh` | RabbitMQ, MongoDB, MQTT with its alert, and S3 credentials: TLS, refused clients, restart with the same data |
| `tests/cicd/test-database-bootstrap.sh` | Real migrations of the three services, isolation, PostGIS, backup and restore |
| `tests/cicd/test-supabase-backup.sh` | Encrypted backup of Deduplication, refused cases, restore with the same content and protection |
| `tests/cicd/test-realm-reconcile.sh` | Audiences, and the service account of Organization |

The images of Organization, Reports, Enrichment, Deduplication (posts and API) and Scraper (migration and publication) also ran by hand against those brokers, with the
variables of Terraform. That run found that the candidate image of Organization had no RDS certificate; `scripts/candidate-images.py` is corrected.

## Pending in AWS

- [ ] Trust of `LabRole`, and memory of the data host with the two new containers.
- [ ] Routes: 200 without a token for Map; 401, 403 and 429 for the others; and the existing routes before and after.
- [ ] Real S3 access with the limited sessions. The local test only checks the policy and that each SDK receives its credentials.
- [ ] Supabase, the model provider and the scraper with real sources.
- [ ] `up` and `down` inside their time with all the services.
- [ ] MQTT with a real collection, and after a rebuild.
- [ ] Stretch: automatic scaling and a rehearsal of the rollback of the routes.
