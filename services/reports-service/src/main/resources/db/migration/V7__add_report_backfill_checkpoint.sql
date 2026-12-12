CREATE TABLE report_backfill (
    id uuid PRIMARY KEY,
    report_id uuid,
    created_from timestamptz,
    created_before timestamptz,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    cursor_id uuid,
    next_batch bigint NOT NULL DEFAULT 0,
    enqueued_count bigint NOT NULL DEFAULT 0,
    complete boolean NOT NULL DEFAULT false
);
