CREATE TABLE failed_event (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id uuid,
    event_type varchar(80),
    payload text NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    last_error varchar(1000),
    next_attempt_at timestamptz,
    resolved_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX failed_event_unresolved_event_idx
    ON failed_event(event_id) WHERE resolved_at IS NULL AND event_id IS NOT NULL;
CREATE INDEX failed_event_due_idx
    ON failed_event(next_attempt_at) WHERE resolved_at IS NULL;
