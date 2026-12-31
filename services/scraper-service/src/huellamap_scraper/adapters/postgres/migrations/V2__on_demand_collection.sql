-- The checkpoint keeps the interval that was read completely. A row of V1 already means that: complete from start_at to its newest post.
ALTER TABLE checkpoint RENAME COLUMN start_at TO covered_from;
ALTER TABLE checkpoint RENAME COLUMN last_published_at TO covered_until;
-- How the source is written in the authorized list, because an address can have a name instead of the identifier.
ALTER TABLE checkpoint ADD COLUMN source_key text;

-- Each collection that an administrator asked for. Only counts and times: no content of any post.
CREATE TABLE collection_run (
    run_id uuid PRIMARY KEY,
    requested_by uuid NOT NULL,
    requested_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    state text NOT NULL DEFAULT 'REQUESTED' CHECK (state IN ('REQUESTED', 'RUNNING', 'COMPLETED', 'FAILED', 'INTERRUPTED')),
    reason text CHECK (reason ~ '^[A-Z_]{1,40}$'),
    sources_total integer NOT NULL DEFAULT 0,
    sources_done integer NOT NULL DEFAULT 0,
    posts_found integer NOT NULL DEFAULT 0,
    posts_stored integer NOT NULL DEFAULT 0,
    failures integer NOT NULL DEFAULT 0,
    CHECK ((state IN ('REQUESTED', 'RUNNING')) = (finished_at IS NULL))
);
-- The database itself refuses a second collection while one is waiting or running.
CREATE UNIQUE INDEX collection_run_active ON collection_run ((true)) WHERE finished_at IS NULL;
CREATE INDEX collection_run_recent ON collection_run (requested_at DESC);
