# Nine-service QA architecture

This view describes the topology exercised in [session 2B](qa-migration-session-2.md#result-of-session-2b), sealed as `qa-1fce6b815c33-53060814051-1`. It does not describe current uptime or certify unfinished release acceptance. Terraform makes the five Sprint 3 and 4 additions optional on a clean bootstrap.

```mermaid
flowchart LR
    Clients["Web, Android and Windows"] -->|HTTPS| Public["Public ALB"]
    Clients -->|HTTPS API| Gateway["API Gateway HTTP API"]
    Gateway --> Link["VPC Link"]
    Link --> Internal["Internal ALB"]
    Public --> Web["Web · ECS Fargate"]
    Public --> Identity["Identity · Keycloak"]
    Internal --> APIs["Routed service APIs · ECS Fargate"]
    APIs --> R["Reports"]
    APIs --> S["Search"]
    APIs --> A["Analytics"]
    APIs --> M["Map"]
    APIs --> O["Organization"]
    APIs --> C["Scraper"]
    APIs --> E["Enrichment"]
    APIs --> D["Deduplication"]
    C --> Task["On-demand collection task"]
```

Service boxes are independent Fargate workloads. The diagram groups API ingress and omits overlapping public ALB routes and listener rules. See [HM-68 routes](hm-68-qa-integration.md#where-everything-runs) for methods, role restrictions and the separate private listener for service calls. The Map client uses polling. The [WebSocket ADR](adr/0011-map-push-channel.md) describes a conditional addition. The optional image Lambda and automatic external-post publication are outside this deployed flow.

```mermaid
flowchart LR
    O["Organization"] -->|"Private call with idempotency key"| R["Reports"]
    R -->|"Transactional outbox"| K["Kafka · reports.events"]
    K --> S["Search"]
    K --> A["Analytics"]
    K --> M["Map"]
    K --> D["Deduplication"]
    C["Scraper"] -->|"Outbox · post.collected"| Q["RabbitMQ"]
    Q --> E["Enrichment"]
    E -->|"Enrichment result"| Q
    Q --> D
    D -->|"post.assessed"| Q
    Q -->|"External candidate"| R
    R -->|"Business events when enabled"| N["Private n8n"]
    C -.->|"Collection telemetry"| T["MQTT"]
```

Reports owns the publication decision. External candidates follow the configured moderation policy. Kafka snapshots rebuild projections and do not trigger n8n actions. RabbitMQ messages carry object references. Image bytes stay in private object storage.

| Owner | Data and authority |
|---|---|
| Identity | Keycloak owns the realm, user and client state and signing material in its PostgreSQL database. Other services validate the issuer and applicable audiences. |
| Reports | Amazon RDS PostgreSQL/PostGIS owns report state, ownership, photo references and the outbox. Amazon S3 owns the photo bytes. The private storage broker mediates Reports access. |
| Search | Its RDS PostgreSQL database owns the projection ledger, pending index operations and recovery state. Elasticsearch holds a rebuildable query projection. |
| Analytics and Map | Each owns its own RDS PostgreSQL projection of Kafka report events. Map uses PostGIS. Reports remains the source for report state. |
| Organization | Its RDS PostgreSQL database owns organizations, memberships, invitations and batch state. Its private S3 namespaces hold batch inputs and exports. |
| Scraper | Its RDS PostgreSQL database owns collections, external post records and its outbox. Its private S3 namespace holds raw image objects. |
| Enrichment | Its MongoDB database on the private data host owns structured extraction and classification results. |
| Deduplication | Its separate Supabase PostgreSQL database owns embeddings, the pgvector index and duplicate assessments. It also consumes native report events. |
| n8n | Its own RDS PostgreSQL database holds automation state. The existing encryption key is needed for credential recovery. It is a supporting runtime, alongside Kafka, Elasticsearch, RabbitMQ and MQTT. |

The [ephemeral QA runbook](ephemeral-qa.md) defines the persistent and disposable states. RDS recovery evidence is separate from S3 object verification, data-volume recovery and the [Supabase backup](hm-68-qa-integration.md#supabase). See [session 2B](qa-migration-session-2.md#result-of-session-2b) for recorded backup and restore results and the [acceptance matrix](final-acceptance.md#outstanding-evidence-matrix) for the unresolved checks.
