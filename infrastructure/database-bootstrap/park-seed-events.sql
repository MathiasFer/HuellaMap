-- The demo seed holds its events with claimed_until = infinity. Since V11, Reports publishes the events of a report in order, so a held event
-- blocks every later one of the same report, also the snapshot of a backfill. A parked event does not block, and it is never published.
-- It is not marked as published, because it was not. APPLY=0 only checks.
\set ON_ERROR_STOP on
SET lock_timeout = '5s';
BEGIN;
SET LOCAL ROLE reports;
CREATE TEMP TABLE held ON COMMIT DROP AS
  SELECT id, published_at, parked_at, attempts, claimed_until FROM outbox_event WHERE last_error = 'qa-demo-seed qa-demo-v1 held; release explicitly';
SELECT count(*) = 140 AND bool_and(published_at IS NULL AND attempts = 0 AND claimed_until = 'infinity') AS expected,
       count(*) FILTER (WHERE parked_at IS NULL) AS waiting FROM held \gset
\echo held seed events that are not parked: :waiting
\if :expected
\else
  DO $$ BEGIN RAISE EXCEPTION 'These are not the 140 held events of the seed. Nothing was changed'; END $$;
\endif
\if :apply
  UPDATE outbox_event SET parked_at = now() WHERE parked_at IS NULL AND id IN (SELECT id FROM held);
\endif
COMMIT;
