ALTER TABLE outbox_event ADD COLUMN parked_at timestamptz;
CREATE INDEX outbox_event_pending_aggregate_idx ON outbox_event (aggregate_id, created_at, id)
    WHERE published_at IS NULL AND parked_at IS NULL;
