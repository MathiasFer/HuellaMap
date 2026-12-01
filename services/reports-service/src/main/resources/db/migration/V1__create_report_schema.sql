CREATE TABLE locality (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name varchar(100) NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE reports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    publisher_id uuid NOT NULL,
    type varchar(16) NOT NULL CHECK (type IN ('LOST', 'FOUND', 'ADOPTION')),
    species varchar(16) NOT NULL CHECK (species IN ('DOG', 'CAT', 'OTHER')),
    sex varchar(16) NOT NULL CHECK (sex IN ('MALE', 'FEMALE', 'UNKNOWN')),
    size varchar(80) NOT NULL,
    age_range varchar(80) NOT NULL,
    colors text[] NOT NULL CHECK (cardinality(colors) BETWEEN 1 AND 5),
    description varchar(2000) NOT NULL,
    location geography(Point, 4326) NOT NULL,
    location_accuracy_meters double precision NOT NULL CHECK (location_accuracy_meters BETWEEN 0 AND 100000),
    locality_id uuid REFERENCES locality(id),
    status varchar(16) NOT NULL DEFAULT 'PUBLISHED' CHECK (status IN ('PUBLISHED', 'CLOSED', 'REMOVED')),
    closure_reason varchar(16) CHECK (closure_reason IN ('REUNITED', 'ADOPTED', 'EXPIRED', 'REMOVED')),
    valid_until timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version bigint NOT NULL DEFAULT 0,
    CHECK (valid_until > created_at),
    CHECK ((status = 'PUBLISHED' AND closure_reason IS NULL) OR (status <> 'PUBLISHED' AND closure_reason IS NOT NULL))
);

CREATE TABLE report_images (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    report_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    object_key varchar(512) NOT NULL UNIQUE,
    content_type varchar(32) NOT NULL CHECK (content_type IN ('image/jpeg', 'image/png', 'image/webp')),
    size_bytes bigint NOT NULL CHECK (size_bytes BETWEEN 1 AND 5242880),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE report_field_provenance (
    report_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    field_name varchar(80) NOT NULL,
    source varchar(24) NOT NULL CHECK (source IN ('USER', 'AI_SUGGESTION', 'SYSTEM')),
    actor_id uuid,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (report_id, field_name)
);

CREATE TABLE report_status_history (
    id bigserial PRIMARY KEY,
    report_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    old_status varchar(16),
    new_status varchar(16) NOT NULL,
    closure_reason varchar(16),
    note varchar(1000),
    actor_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE outbox_event (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    aggregate_id uuid NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    event_type varchar(80) NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    attempts integer NOT NULL DEFAULT 0,
    last_error varchar(500),
    claimed_until timestamptz
);

CREATE INDEX outbox_event_pending_idx ON outbox_event(created_at) WHERE published_at IS NULL;
CREATE INDEX reports_public_search_idx ON reports(status, type, species, valid_until);
CREATE INDEX reports_publisher_idx ON reports(publisher_id, created_at DESC);
CREATE INDEX reports_location_idx ON reports USING gist(location);
CREATE INDEX report_images_report_idx ON report_images(report_id);

CREATE TABLE processed_event (
    event_id uuid PRIMARY KEY,
    processed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ai_analysis_rate_limit (
    subject_id uuid PRIMARY KEY,
    window_started_at timestamptz NOT NULL,
    request_count integer NOT NULL CHECK (request_count > 0)
);
