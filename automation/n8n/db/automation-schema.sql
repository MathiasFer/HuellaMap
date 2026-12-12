-- HuellaMap n8n automation state (HM-43).
--
-- Idempotent: safe to re-apply on every import. Contains no secrets. Apply as a superuser or as a
-- role that can create roles, in the database that n8n uses. The workflow connects as
-- automation_workflow, which can only execute the SECURITY DEFINER functions below; it cannot read
-- or modify the tables directly. n8n's own tables stay in the public schema of the same database
-- and are owned by the n8n application role.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'automation_owner') THEN
        CREATE ROLE automation_owner NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'automation_workflow') THEN
        CREATE ROLE automation_workflow NOLOGIN;
    END IF;
END
$$;

CREATE SCHEMA IF NOT EXISTS automation AUTHORIZATION automation_owner;
REVOKE ALL ON SCHEMA automation FROM PUBLIC;
GRANT USAGE ON SCHEMA automation TO automation_workflow;

SET ROLE automation_owner;

-- Single-row configuration. The receipt must outlive the maximum accepted event age so that any
-- event young enough to be processed is still deduplicated against its receipt.
CREATE TABLE IF NOT EXISTS automation.settings (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    max_event_age interval NOT NULL DEFAULT interval '7 days',
    processing_lease interval NOT NULL DEFAULT interval '2 minutes',
    receipt_retention interval NOT NULL DEFAULT interval '30 days',
    CONSTRAINT settings_retention_covers_age CHECK (receipt_retention >= max_event_age + interval '1 day'),
    CONSTRAINT settings_lease_bounds CHECK (processing_lease BETWEEN interval '10 seconds' AND interval '30 minutes')
);
INSERT INTO automation.settings DEFAULT VALUES ON CONFLICT DO NOTHING;

-- One receipt per eventId. Status lifecycle:
--   PROCESSING (leased) -> COMPLETED
--   PROCESSING -> FAILED (action failed; the next delivery reclaims it)
--   PROCESSING with an expired lease (interrupted execution) -> reclaimed by the next delivery
--   SKIPPED (stale or excluded; never acted on)
CREATE TABLE IF NOT EXISTS automation.event_receipt (
    event_id uuid PRIMARY KEY,
    aggregate_id uuid NOT NULL,
    event_type varchar(40) NOT NULL,
    schema_version smallint NOT NULL CHECK (schema_version IN (1, 2)),
    occurred_at timestamptz NOT NULL,
    status varchar(12) NOT NULL CHECK (status IN ('PROCESSING', 'COMPLETED', 'FAILED', 'SKIPPED')),
    attempts integer NOT NULL DEFAULT 1 CHECK (attempts >= 1),
    lease_until timestamptz,
    outcome varchar(40),
    last_error varchar(200),
    received_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    CONSTRAINT event_receipt_lease CHECK ((status = 'PROCESSING') = (lease_until IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS event_receipt_received_idx ON automation.event_receipt (received_at);
CREATE INDEX IF NOT EXISTS event_receipt_open_idx
    ON automation.event_receipt (status, updated_at) WHERE status IN ('PROCESSING', 'FAILED');

-- The business effect of the workflow: one Spanish internal notification per event and action.
-- The primary key makes the effect idempotent; it is written in the same transaction that
-- completes the receipt.
CREATE TABLE IF NOT EXISTS automation.notification (
    event_id uuid NOT NULL,
    action varchar(40) NOT NULL,
    report_id uuid NOT NULL,
    kind varchar(40) NOT NULL,
    message varchar(300) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (event_id, action)
);
CREATE INDEX IF NOT EXISTS notification_created_idx ON automation.notification (created_at);

-- Claims an event for processing. Decisions:
--   PROCEED      the caller owns the lease and must complete or fail the event
--   DUPLICATE    already completed; message carries the stored notification
--   SKIPPED      never acted on (message carries the reason, e.g. STALE)
--   IN_PROGRESS  another execution holds a live lease
--   CONFLICT     the eventId was seen with a different aggregate or event type
CREATE OR REPLACE FUNCTION automation.claim_event(
    p_event_id uuid, p_aggregate_id uuid, p_event_type text, p_schema_version integer,
    p_occurred_at timestamptz)
RETURNS TABLE (decision text, attempts integer, message text)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    cfg automation.settings;
    rec automation.event_receipt;
BEGIN
    SELECT * INTO STRICT cfg FROM automation.settings;
    LOOP
        SELECT * INTO rec FROM automation.event_receipt r WHERE r.event_id = p_event_id FOR UPDATE;
        IF FOUND THEN
            IF rec.aggregate_id <> p_aggregate_id OR rec.event_type <> p_event_type THEN
                RETURN QUERY SELECT 'CONFLICT'::text, rec.attempts, NULL::text;
                RETURN;
            END IF;
            IF rec.status = 'COMPLETED' THEN
                RETURN QUERY SELECT 'DUPLICATE'::text, rec.attempts,
                    (SELECT n.message::text FROM automation.notification n
                      WHERE n.event_id = p_event_id ORDER BY n.created_at LIMIT 1);
                RETURN;
            END IF;
            IF rec.status = 'SKIPPED' THEN
                RETURN QUERY SELECT 'SKIPPED'::text, rec.attempts, rec.outcome::text;
                RETURN;
            END IF;
            IF rec.status = 'PROCESSING' AND rec.lease_until > now() THEN
                RETURN QUERY SELECT 'IN_PROGRESS'::text, rec.attempts, NULL::text;
                RETURN;
            END IF;
            -- FAILED, or PROCESSING whose execution was interrupted: take over the lease.
            UPDATE automation.event_receipt r
               SET status = 'PROCESSING', attempts = r.attempts + 1,
                   lease_until = now() + cfg.processing_lease, updated_at = now()
             WHERE r.event_id = p_event_id
            RETURNING * INTO rec;
            RETURN QUERY SELECT 'PROCEED'::text, rec.attempts, NULL::text;
            RETURN;
        END IF;

        IF p_occurred_at < now() - cfg.max_event_age THEN
            -- Historical replay or a backlog older than the supported window: record, never act.
            INSERT INTO automation.event_receipt AS r
                (event_id, aggregate_id, event_type, schema_version, occurred_at, status, outcome, completed_at)
            VALUES (p_event_id, p_aggregate_id, p_event_type, p_schema_version, p_occurred_at,
                    'SKIPPED', 'STALE', now())
            ON CONFLICT (event_id) DO NOTHING;
            IF FOUND THEN
                RETURN QUERY SELECT 'SKIPPED'::text, 1, 'STALE'::text;
                RETURN;
            END IF;
        ELSE
            INSERT INTO automation.event_receipt AS r
                (event_id, aggregate_id, event_type, schema_version, occurred_at, status, lease_until)
            VALUES (p_event_id, p_aggregate_id, p_event_type, p_schema_version, p_occurred_at,
                    'PROCESSING', now() + cfg.processing_lease)
            ON CONFLICT (event_id) DO NOTHING;
            IF FOUND THEN
                RETURN QUERY SELECT 'PROCEED'::text, 1, NULL::text;
                RETURN;
            END IF;
        END IF;
        -- A concurrent delivery inserted the receipt first; re-read it under lock.
    END LOOP;
END
$$;

-- Performs the business effect and completes the receipt atomically. Idempotent.
CREATE OR REPLACE FUNCTION automation.complete_event(
    p_event_id uuid, p_action text, p_kind text, p_message text)
RETURNS TABLE (decision text, message text)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    rec automation.event_receipt;
BEGIN
    SELECT * INTO rec FROM automation.event_receipt r WHERE r.event_id = p_event_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'automation receipt % does not exist', p_event_id USING ERRCODE = 'no_data_found';
    END IF;
    IF rec.status = 'SKIPPED' THEN
        RAISE EXCEPTION 'automation receipt % was skipped', p_event_id USING ERRCODE = 'check_violation';
    END IF;
    INSERT INTO automation.notification (event_id, action, report_id, kind, message)
    VALUES (p_event_id, p_action, rec.aggregate_id, p_kind, p_message)
    ON CONFLICT (event_id, action) DO NOTHING;
    UPDATE automation.event_receipt r
       SET status = 'COMPLETED', outcome = p_action, lease_until = NULL, last_error = NULL,
           completed_at = COALESCE(r.completed_at, now()), updated_at = now()
     WHERE r.event_id = p_event_id;
    RETURN QUERY SELECT CASE WHEN rec.status = 'COMPLETED' THEN 'DUPLICATE' ELSE 'COMPLETED' END,
        (SELECT n.message::text FROM automation.notification n
          WHERE n.event_id = p_event_id AND n.action = p_action);
END
$$;

-- Releases the lease after a failed action so that the next delivery can retry it at once.
CREATE OR REPLACE FUNCTION automation.fail_event(p_event_id uuid, p_error text)
RETURNS void
LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    UPDATE automation.event_receipt r
       SET status = 'FAILED', lease_until = NULL, last_error = left(p_error, 200), updated_at = now()
     WHERE r.event_id = p_event_id AND r.status = 'PROCESSING';
$$;

-- Deletes receipts and notifications older than the retention window, in bounded batches.
CREATE OR REPLACE FUNCTION automation.prune_expired(p_batch integer DEFAULT 5000)
RETURNS TABLE (receipts bigint, notifications bigint)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    cutoff timestamptz;
    deleted_receipts bigint;
    deleted_notifications bigint;
BEGIN
    SELECT now() - s.receipt_retention INTO STRICT cutoff FROM automation.settings s;
    WITH doomed AS (
        SELECT n.event_id, n.action FROM automation.notification n
         WHERE n.created_at < cutoff LIMIT p_batch)
    DELETE FROM automation.notification n USING doomed d
     WHERE n.event_id = d.event_id AND n.action = d.action;
    GET DIAGNOSTICS deleted_notifications = ROW_COUNT;
    WITH doomed AS (
        SELECT r.event_id FROM automation.event_receipt r
         WHERE r.received_at < cutoff AND r.status IN ('COMPLETED', 'SKIPPED', 'FAILED') LIMIT p_batch)
    DELETE FROM automation.event_receipt r USING doomed d WHERE r.event_id = d.event_id;
    GET DIAGNOSTICS deleted_receipts = ROW_COUNT;
    RETURN QUERY SELECT deleted_receipts, deleted_notifications;
END
$$;

-- Operator view: no payloads, only identifiers and lifecycle state.
CREATE OR REPLACE VIEW automation.event_status AS
SELECT status, outcome, count(*) AS events, min(received_at) AS oldest, max(updated_at) AS latest
  FROM automation.event_receipt
 GROUP BY status, outcome;

RESET ROLE;

REVOKE ALL ON ALL TABLES IN SCHEMA automation FROM PUBLIC;
REVOKE ALL ON FUNCTION automation.claim_event(uuid, uuid, text, integer, timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION automation.complete_event(uuid, text, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION automation.fail_event(uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION automation.prune_expired(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION automation.claim_event(uuid, uuid, text, integer, timestamptz) TO automation_workflow;
GRANT EXECUTE ON FUNCTION automation.complete_event(uuid, text, text, text) TO automation_workflow;
GRANT EXECUTE ON FUNCTION automation.fail_event(uuid, text) TO automation_workflow;
GRANT EXECUTE ON FUNCTION automation.prune_expired(integer) TO automation_workflow;
