-- The demo seed holds its events with claimed_until = infinity. Since V11, Reports publishes the events of a report in order, so a held event
-- blocks every later one of the same report, also the snapshot of a backfill. A parked event does not block, and it is never published.
-- It is not marked as published, because it was not. ACTION: check changes nothing, park sets parked_at, and undo clears it again.
-- EVIDENCE is the hash of every other column of the rows: it must be the same in every line, before and after both actions.
\set ON_ERROR_STOP on
SET lock_timeout = '5s';
BEGIN;
SET LOCAL ROLE reports;
CREATE TEMP TABLE held ON COMMIT DROP AS
  SELECT id, published_at, parked_at, attempts, claimed_until FROM outbox_event WHERE last_error = 'qa-demo-seed qa-demo-v1 held; release explicitly' FOR UPDATE;
CREATE TEMP VIEW evidence AS SELECT count(*) AS events, count(o.parked_at) AS parked,
  encode(sha256(convert_to(string_agg((to_jsonb(o) - 'parked_at')::text, chr(10) ORDER BY o.id), 'UTF8')), 'hex') AS hash
  FROM outbox_event o JOIN held USING (id);
SELECT count(*) = 140 AND bool_and(published_at IS NULL AND attempts = 0 AND claimed_until = 'infinity') AS expected FROM held \gset
SELECT events, parked, hash FROM evidence \gset
\echo EVIDENCE action=:action moment=before events=:events parked=:parked sha256=:hash
\if :expected
\else
  DO $$ BEGIN RAISE EXCEPTION 'These are not the 140 held events of the seed. Nothing was changed'; END $$;
\endif
UPDATE outbox_event SET parked_at = now() WHERE :'action' = 'park' AND parked_at IS NULL AND id IN (SELECT id FROM held);
UPDATE outbox_event SET parked_at = NULL WHERE :'action' = 'undo' AND parked_at IS NOT NULL AND id IN (SELECT id FROM held);
SELECT parked AS parked_after, hash = :'hash' AS same FROM evidence \gset
\echo EVIDENCE action=:action moment=after events=:events parked=:parked_after sha256=:hash same=:same
\if :same
\else
  DO $$ BEGIN RAISE EXCEPTION 'Another column changed. Nothing was saved'; END $$;
\endif
COMMIT;
