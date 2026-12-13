-- Analytics owns this database exclusively. Nothing here is a copy of Reports tables: it is a
-- projection built from Reports events, and it holds no personal data (no publisher or actor ids,
-- descriptions, breeds, colors, coordinates or message bodies).

-- One row per report: its current classification and lifecycle. Indicators are SQL aggregations
-- over these rows, so a report whose species or locality changes moves between groups instead of
-- being counted in both (no incremental counters to reconcile).
CREATE TABLE report_fact (
    report_id          uuid PRIMARY KEY,
    -- Classification (null until an event that carries it arrives).
    report_type        varchar(16) CHECK (report_type IN ('LOST', 'SIGHTED', 'FOUND', 'ADOPTION')),
    species            varchar(16) CHECK (species IN ('DOG', 'CAT', 'OTHER')),
    sex                varchar(16) CHECK (sex IN ('MALE', 'FEMALE', 'UNKNOWN')),
    size_category      varchar(16) CHECK (size_category IN ('SMALL', 'MEDIUM', 'LARGE', 'OTHER')),
    age_category       varchar(16) CHECK (age_category IN ('YOUNG', 'JUVENILE', 'ADULT', 'SENIOR', 'OTHER')),
    locality           varchar(100),
    locality_key       varchar(100),
    created_at         timestamptz,
    valid_until        timestamptz,
    data_level         varchar(16) CHECK (data_level IN ('MINIMAL', 'FULL')),
    attributes_version bigint CHECK (attributes_version >= 0),
    -- Lifecycle.
    status             varchar(16) CHECK (status IN ('PUBLISHED', 'CLOSED', 'REMOVED')),
    closure_reason     varchar(16) CHECK (closure_reason IN ('REUNITED', 'ADOPTED', 'EXPIRED', 'REMOVED')),
    closed_at          timestamptz,
    lifecycle_version  bigint CHECK (lifecycle_version >= 0),
    projected_at       timestamptz NOT NULL DEFAULT now(),
    CHECK ((report_type IS NULL) = (species IS NULL) AND (report_type IS NULL) = (created_at IS NULL)
           AND (report_type IS NULL) = (data_level IS NULL)),
    CHECK (status IS NOT NULL OR (closure_reason IS NULL AND closed_at IS NULL)),
    -- A row exists only once an event carried facts: no empty placeholder rows.
    CHECK (report_type IS NOT NULL OR status IS NOT NULL),
    CHECK (status <> 'PUBLISHED' OR (closure_reason IS NULL AND closed_at IS NULL))
);

-- Cohort selection is always by creation date, optionally by type/species and locality.
CREATE INDEX report_fact_created_idx ON report_fact (created_at) INCLUDE (report_type, species, status)
    WHERE created_at IS NOT NULL;
CREATE INDEX report_fact_type_species_created_idx ON report_fact (report_type, species, created_at)
    WHERE created_at IS NOT NULL;
CREATE INDEX report_fact_locality_created_idx ON report_fact (locality_key, created_at)
    WHERE created_at IS NOT NULL;
-- Resolution trend places declared resolutions by closure time.
CREATE INDEX report_fact_closed_idx ON report_fact (closed_at) WHERE closed_at IS NOT NULL;

-- Idempotent consumer inbox: one row per event id, written in the same transaction as the facts.
CREATE TABLE processed_event (
    event_id          uuid PRIMARY KEY,
    report_id         uuid NOT NULL,
    event_type        varchar(64) NOT NULL,
    schema_version    integer NOT NULL,
    aggregate_version bigint,
    outcome           varchar(16) NOT NULL
        CHECK (outcome IN ('APPLIED', 'UNCHANGED', 'STALE', 'CONFLICT', 'SKIPPED')),
    topic             varchar(249) NOT NULL,
    partition_no      integer NOT NULL,
    record_offset     bigint NOT NULL,
    processed_at      timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX processed_event_processed_at_idx ON processed_event (processed_at);

-- Quarantine of rejected events, without their bodies: coordinates to read them again from
-- Kafka, a hash to prove it is the same record, a stable reason and a fixed technical detail.
-- An entry without a hash (an empty message) can never be repaired, only discarded.
CREATE TABLE quarantined_event (
    id                bigserial PRIMARY KEY,
    topic             varchar(249) NOT NULL,
    partition_no      integer NOT NULL,
    record_offset     bigint NOT NULL,
    -- Identity of the rejected record, used to verify a repair reads back the same event. Only
    -- well-formed UUIDs and the version are kept; never any other content of the message.
    event_id          uuid,
    report_id         uuid,
    aggregate_version bigint,
    reason_code       varchar(64) NOT NULL,
    detail            varchar(500),
    payload_bytes     integer,
    payload_sha256    char(64),
    status            varchar(16) NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'REPROCESSED', 'DISCARDED')),
    attempts          integer NOT NULL DEFAULT 0,
    last_attempt      varchar(64),
    resolution        varchar(500),
    first_seen_at     timestamptz NOT NULL DEFAULT now(),
    resolved_at       timestamptz,
    UNIQUE (topic, partition_no, record_offset, reason_code),
    CHECK ((status = 'OPEN') = (resolved_at IS NULL))
);

CREATE INDEX quarantined_event_status_idx ON quarantined_event (status, first_seen_at);

-- First and last offset projected per partition: whether the projection saw the whole log.
CREATE TABLE source_coverage (
    topic        varchar(249) NOT NULL,
    partition_no integer NOT NULL,
    first_offset bigint NOT NULL,
    last_offset  bigint NOT NULL,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (topic, partition_no)
);
