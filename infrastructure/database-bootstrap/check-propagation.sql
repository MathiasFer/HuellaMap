-- After the backfill: did every report reach the projections, and can each application role enter only its own database?
-- It only reads, and it prints counts and role names.
\set ON_ERROR_STOP on
SET default_transaction_read_only = on;
SELECT count(*) AS reports, count(*) FILTER (WHERE EXISTS (SELECT FROM outbox_event o WHERE o.aggregate_id = r.id
         AND o.event_type = 'ReportSnapshot' AND o.published_at IS NOT NULL)) AS snapshots FROM reports r \gset
SELECT count(*) FILTER (WHERE published_at IS NULL AND parked_at IS NULL) AS waiting,
       count(*) FILTER (WHERE last_error LIKE 'qa-demo-seed % held; release explicitly' AND published_at IS NOT NULL) AS released FROM outbox_event \gset
SELECT coalesce(string_agg(r.rolname || ' in ' || d.datname, ', ' ORDER BY 1), 'none') AS crossed
  FROM pg_roles r CROSS JOIN pg_database d
  WHERE r.rolname IN ('keycloak', 'reports', 'search_runtime', 'search_migrator', 'analytics', 'n8n', 'map', 'organizations', 'scraper')
    AND d.datname IN ('keycloak', 'reports', 'search', 'analytics', 'n8n', 'map', 'organizations', 'scraper')
    AND d.datname <> split_part(r.rolname, '_', 1) AND has_database_privilege(r.oid, d.oid, 'CONNECT') \gset
\connect analytics
SET default_transaction_read_only = on;
SELECT (SELECT count(*) FROM report_fact) AS analytics, (SELECT count(*) FROM quarantined_event) AS analytics_quarantine \gset
\connect map
SET default_transaction_read_only = on;
SELECT (SELECT count(*) FROM map_report) AS map, (SELECT count(*) FROM quarantined_event) AS map_quarantine \gset
\echo PROPAGATION reports=:reports snapshots=:snapshots waiting=:waiting seed_released=:released analytics=:analytics map=:map quarantined=:analytics_quarantine+:map_quarantine
\echo ISOLATION roles that can enter another database: :crossed
SELECT :reports > 0 AND :snapshots = :reports AND :waiting = 0 AND :released = 0 AND :analytics = :reports AND :map = :reports
       AND :analytics_quarantine + :map_quarantine = 0 AND :'crossed' = 'none' AS complete \gset
\if :complete
\echo RESULT complete
\else
DO $$ BEGIN RAISE EXCEPTION 'Not complete. Nothing was changed'; END $$;
\endif
