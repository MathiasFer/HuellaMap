-- HM-43: bounded n8n delivery retries with an explicit dead letter.
-- attempts counts deliveries that n8n answered with a failure (budget N8N_MAX_ATTEMPTS).
-- unavailable_retries counts deliveries that could not reach the workflow; they do not consume
-- the budget, so a temporary n8n outage never dead-letters an event.
ALTER TABLE failed_event
    ADD COLUMN unavailable_retries integer NOT NULL DEFAULT 0,
    ADD COLUMN last_failure_kind varchar(20),
    ADD COLUMN dead_lettered_at timestamptz;

-- Rows stored without a retry schedule (unparseable messages) were already waiting for an operator.
UPDATE failed_event
   SET dead_lettered_at = updated_at,
       last_failure_kind = 'MALFORMED'
 WHERE resolved_at IS NULL
   AND next_attempt_at IS NULL;

-- Before V8 every recovery claim incremented attempts, whether n8n failed or was unreachable.
-- Keep that history as unavailable retries and give scheduled rows a fresh failure budget, so a
-- legacy row is not dead-lettered by its first classified failure.
UPDATE failed_event
   SET unavailable_retries = attempts,
       attempts = 0
 WHERE resolved_at IS NULL
   AND next_attempt_at IS NOT NULL;

ALTER TABLE failed_event
    ADD CONSTRAINT failed_event_dead_letter_unscheduled
        CHECK (dead_lettered_at IS NULL OR next_attempt_at IS NULL),
    ADD CONSTRAINT failed_event_failure_kind
        CHECK (last_failure_kind IS NULL
               OR last_failure_kind IN ('MALFORMED', 'UNAVAILABLE', 'TRANSIENT', 'PERMANENT'));

CREATE INDEX failed_event_dead_letter_idx
    ON failed_event(dead_lettered_at) WHERE resolved_at IS NULL AND dead_lettered_at IS NOT NULL;
