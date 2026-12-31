-- PostGIS must exist or be creatable by the migration role. Managed databases create it once with
-- the administrator role, as Reports already does (infrastructure/database-bootstrap).
CREATE EXTENSION IF NOT EXISTS postgis;

-- One row per known report. A closed, withdrawn or expired report keeps only its id and version, so
-- that a late event cannot bring it back; its location and attributes are erased.
CREATE TABLE map_report (
    report_id         uuid PRIMARY KEY,
    version           bigint CHECK (version >= 0),
    removed           boolean NOT NULL,
    unordered_removal boolean NOT NULL DEFAULT false,
    type              varchar(16) CHECK (type IN ('LOST', 'SIGHTED', 'FOUND', 'ADOPTION')),
    species           varchar(16) CHECK (species IN ('DOG', 'CAT', 'OTHER')),
    locality          text,
    -- When the report was published in HuellaMap, not when the animal was lost or seen.
    published_at      timestamptz,
    valid_until       timestamptz,
    -- Approximate public location (three decimals). Null when the report has none.
    location          geometry(Point, 4326),
    -- Provenance (native or imported). Report events do not carry it yet, so it is always null and
    -- the source filter stays disabled (docs/map-service.md).
    source            varchar(32),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CHECK (removed OR (version IS NOT NULL AND type IS NOT NULL AND species IS NOT NULL
                       AND published_at IS NOT NULL AND valid_until IS NOT NULL)),
    CHECK (NOT removed OR (type IS NULL AND species IS NULL AND locality IS NULL AND published_at IS NULL
                           AND valid_until IS NULL AND location IS NULL AND source IS NULL)),
    CHECK (NOT unordered_removal OR removed)
);

CREATE INDEX map_report_location_idx ON map_report USING gist (location) WHERE NOT removed;
CREATE INDEX map_report_expiry_idx ON map_report (valid_until) WHERE NOT removed;

-- Records that can never be processed: where they are, why, size and hash. Never their content.
CREATE TABLE quarantined_event (
    topic          varchar(249) NOT NULL,
    partition_no   integer NOT NULL,
    record_offset  bigint NOT NULL,
    event_id       uuid,
    report_id      uuid,
    reason_code    varchar(64) NOT NULL,
    detail         varchar(500),
    payload_bytes  integer,
    payload_sha256 char(64),
    seen_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (topic, partition_no, record_offset)
);
