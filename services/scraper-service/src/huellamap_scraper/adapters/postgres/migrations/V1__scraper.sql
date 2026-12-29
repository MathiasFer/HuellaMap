CREATE TABLE post (
    post_id uuid PRIMARY KEY,
    platform text NOT NULL,
    source_id text NOT NULL,
    source_post_id text NOT NULL,
    source_type text NOT NULL CHECK (source_type IN ('GROUP', 'PROFILE')),
    source_name text,
    is_monitored_source boolean NOT NULL,
    post_url text NOT NULL,
    description text NOT NULL,
    sensitive_info_types text[] NOT NULL,
    sanitizer_version text NOT NULL,
    published_at timestamptz NOT NULL,
    collected_at timestamptz NOT NULL,
    event_state text NOT NULL DEFAULT 'PENDING' CHECK (event_state IN ('PENDING', 'QUEUED', 'EMPTY')),
    UNIQUE (platform, source_id, source_post_id),
    -- The database also refuses to keep who published a post from a profile.
    CHECK (source_type <> 'PROFILE' OR (source_id = 'PROFILE' AND source_name IS NULL AND post_url LIKE '%/groups/%'))
);
CREATE INDEX post_pending ON post (collected_at) WHERE event_state = 'PENDING';

CREATE TABLE post_share (
    post_id uuid NOT NULL REFERENCES post ON DELETE CASCADE,
    source_id text NOT NULL,
    source_post_id text NOT NULL,
    source_name text NOT NULL,
    post_url text NOT NULL,
    published_at timestamptz NOT NULL,
    PRIMARY KEY (post_id, source_id, source_post_id)
);

CREATE TABLE post_image (
    post_id uuid NOT NULL REFERENCES post ON DELETE CASCADE,
    position integer NOT NULL,
    photo_key text NOT NULL,
    -- Temporary link of the platform. It is deleted when the image is settled.
    source_url text,
    state text NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PENDING', 'STORED', 'REJECTED', 'EXPIRED')),
    object_key text,
    sha256 text,
    size_bytes integer,
    PRIMARY KEY (post_id, position),
    CHECK ((state = 'PENDING') = (source_url IS NOT NULL)),
    CHECK ((state = 'STORED') = (object_key IS NOT NULL AND sha256 IS NOT NULL AND size_bytes IS NOT NULL))
);
CREATE INDEX post_image_photo ON post_image (photo_key) WHERE state = 'STORED';

CREATE TABLE checkpoint (
    group_id text PRIMARY KEY,
    start_at timestamptz NOT NULL,
    last_published_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE outbox (
    event_id uuid PRIMARY KEY,
    aggregate_id uuid NOT NULL UNIQUE REFERENCES post (post_id),
    event_type text NOT NULL,
    body jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    last_error text
);
CREATE INDEX outbox_waiting ON outbox (next_attempt_at) WHERE published_at IS NULL;
