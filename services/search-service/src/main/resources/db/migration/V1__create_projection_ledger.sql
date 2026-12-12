-- Search owns this database. Reports data is never read from here; it arrives through events.

-- Per report and index generation: highest applied aggregate version and its content. Kept
-- outside Elasticsearch so that ordering survives document deletion.
CREATE TABLE projection_state (
    projection varchar(120) NOT NULL,
    report_id uuid NOT NULL,
    last_version bigint CHECK (last_version IS NULL OR last_version >= 0),
    removed boolean NOT NULL DEFAULT false,
    unordered_removal boolean NOT NULL DEFAULT false,
    fingerprint varchar(64),
    last_event_id uuid,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (projection, report_id)
);

-- Idempotent-consumer inbox: one row per handled event id and index generation.
CREATE TABLE processed_event (
    projection varchar(120) NOT NULL,
    event_id uuid NOT NULL,
    report_id uuid NOT NULL,
    event_type varchar(80) NOT NULL,
    aggregate_version bigint,
    outcome varchar(24) NOT NULL
        CHECK (outcome IN ('APPLIED', 'UNCHANGED', 'STALE', 'CONFLICT', 'UNORDERED', 'SKIPPED')),
    processed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (projection, event_id)
);

CREATE INDEX processed_event_age_idx ON processed_event(processed_at);

-- Accepted changes not yet confirmed by Elasticsearch, written in the same transaction as the
-- ledger. At most one per report and generation: a newer decision replaces an older one.
CREATE TABLE index_operation (
    projection varchar(120) NOT NULL,
    report_id uuid NOT NULL,
    event_id uuid NOT NULL,
    version bigint NOT NULL CHECK (version >= 0),
    document jsonb,
    enqueued_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0,
    last_error varchar(200),
    PRIMARY KEY (projection, report_id)
);

CREATE INDEX index_operation_age_idx ON index_operation(enqueued_at);

-- Index generations. Live consumers write every ACTIVE and BUILDING generation.
CREATE TABLE index_generation (
    name varchar(120) PRIMARY KEY,
    status varchar(16) NOT NULL CHECK (status IN ('ACTIVE', 'BUILDING', 'RETIRED', 'ABANDONED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    changed_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX index_generation_single_active ON index_generation((status)) WHERE status = 'ACTIVE';

-- Per partition, the first offset the live consumer writes to a BUILDING generation.
CREATE TABLE generation_barrier (
    generation varchar(120) NOT NULL REFERENCES index_generation(name),
    topic varchar(249) NOT NULL,
    partition_no integer NOT NULL CHECK (partition_no >= 0),
    next_offset bigint NOT NULL CHECK (next_offset >= 0),
    PRIMARY KEY (generation, topic, partition_no)
);

-- Live writers hold this row FOR SHARE while handling an event; registering or promoting a
-- generation holds it FOR UPDATE.
CREATE TABLE generation_lock (
    id smallint PRIMARY KEY CHECK (id = 1)
);

INSERT INTO generation_lock (id) VALUES (1);

-- Quarantine. It never stores the message body, only where to find it in the event log and a
-- hash of what was rejected.
CREATE TABLE dead_letter_event (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    topic varchar(249),
    partition_no integer,
    record_offset bigint,
    event_id varchar(64),
    report_id uuid,
    reason_code varchar(40) NOT NULL,
    detail varchar(500),
    payload_bytes integer,
    payload_sha256 char(64),
    occurrences integer NOT NULL DEFAULT 1,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    UNIQUE (topic, partition_no, record_offset, reason_code)
);

CREATE INDEX dead_letter_event_open_idx ON dead_letter_event(first_seen_at) WHERE resolved_at IS NULL;
