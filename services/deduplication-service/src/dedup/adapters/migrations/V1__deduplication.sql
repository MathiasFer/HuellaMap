-- Every name has its schema: Supabase uses a transaction pooler, where search_path does not survive.
-- `public` is the schema that Supabase opens to its HTTP API, so nothing of ours is there.
CREATE SCHEMA IF NOT EXISTS extensions;
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions;

CREATE TABLE dedup.item (
    kind text NOT NULL CHECK (kind IN ('NATIVE', 'EXTERNAL')),
    ref_id uuid NOT NULL,
    version bigint NOT NULL DEFAULT 0,
    type text CHECK (type IN ('LOST', 'FOUND', 'SIGHTED', 'ADOPTION')),
    species text CHECK (species IN ('DOG', 'CAT', 'OTHER')),
    sex text CHECK (sex IN ('MALE', 'FEMALE')),
    size text,
    colors text[] NOT NULL DEFAULT '{}',
    happened_at timestamptz NOT NULL,
    place text,
    latitude double precision,
    longitude double precision,
    text text NOT NULL DEFAULT '',
    text_hash text,
    active boolean NOT NULL,
    canonical_kind text,
    canonical_id uuid,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, ref_id),
    CHECK ((latitude IS NULL) = (longitude IS NULL)),
    CHECK ((canonical_kind IS NULL) = (canonical_id IS NULL)),
    CHECK (kind = 'EXTERNAL' OR canonical_id IS NULL),
    CHECK (canonical_id IS NULL OR (canonical_kind, canonical_id) <> (kind, ref_id))
);
CREATE INDEX item_time ON dedup.item (happened_at);
CREATE INDEX item_text ON dedup.item (text_hash) WHERE text_hash IS NOT NULL;
CREATE INDEX item_canonical ON dedup.item (canonical_kind, canonical_id) WHERE canonical_id IS NOT NULL;

CREATE TABLE dedup.item_image (
    kind text NOT NULL,
    ref_id uuid NOT NULL,
    sha256 text NOT NULL,
    phash bit(64),
    dhash bit(64),
    PRIMARY KEY (kind, ref_id, sha256),
    FOREIGN KEY (kind, ref_id) REFERENCES dedup.item ON DELETE CASCADE
);
CREATE INDEX item_image_sha ON dedup.item_image (sha256);

CREATE TABLE dedup.item_source (
    kind text NOT NULL,
    ref_id uuid NOT NULL,
    url text NOT NULL,
    platform text NOT NULL,
    type text NOT NULL,
    name text,
    published_at timestamptz NOT NULL,
    PRIMARY KEY (kind, ref_id, url),
    FOREIGN KEY (kind, ref_id) REFERENCES dedup.item ON DELETE CASCADE
);

CREATE TABLE dedup.embedding_model (
    name text PRIMARY KEY,
    dimensions integer NOT NULL CHECK (dimensions > 0),
    active boolean NOT NULL
);
CREATE UNIQUE INDEX one_active_model ON dedup.embedding_model (active) WHERE active;

CREATE TABLE dedup.item_embedding (
    kind text NOT NULL,
    ref_id uuid NOT NULL,
    model text NOT NULL REFERENCES dedup.embedding_model,
    embedding extensions.vector NOT NULL,
    PRIMARY KEY (kind, ref_id, model),
    FOREIGN KEY (kind, ref_id) REFERENCES dedup.item ON DELETE CASCADE
);

-- Each revision is also the event to send.
CREATE TABLE dedup.assessment (
    post_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    result text NOT NULL CHECK (result IN ('EXACT_DUPLICATE', 'PROBABLE_DUPLICATE', 'RELATED', 'NEW')),
    recommendation text NOT NULL CHECK (recommendation IN ('PUBLISH', 'ADD_SOURCE', 'REVIEW')),
    event jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    PRIMARY KEY (post_id, revision)
);
CREATE INDEX assessment_waiting ON dedup.assessment (created_at) WHERE published_at IS NULL;

-- Events of Reports that could not be read. Only where they are, never their content.
CREATE TABLE dedup.rejected_event (
    topic text NOT NULL,
    partition integer NOT NULL,
    position bigint NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (topic, partition, position)
);

DO $$
DECLARE name text;
BEGIN
    FOR name IN SELECT tablename FROM pg_tables WHERE schemaname = 'dedup' LOOP
        EXECUTE format('ALTER TABLE dedup.%I ENABLE ROW LEVEL SECURITY', name);
    END LOOP;
    -- The roles of the HTTP API of Supabase. They do not exist in a plain PostgreSQL.
    FOR name IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated') LOOP
        EXECUTE format('REVOKE ALL ON SCHEMA dedup FROM %I', name);
        EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA dedup FROM %I', name);
    END LOOP;
END $$;
