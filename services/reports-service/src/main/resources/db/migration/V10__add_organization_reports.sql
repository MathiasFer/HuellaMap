-- HM-81: reports that the Organization Service creates in bulk. Only a new table, so the previous version keeps working.
-- V9 belongs to HM-80. Merge that one first, because Flyway refuses a lower version after a higher one.
CREATE TABLE organization_report (
    idempotency_key uuid PRIMARY KEY,
    content_sha256 char(64) NOT NULL,
    report_id uuid NOT NULL UNIQUE REFERENCES reports(id),
    -- Only a reference. Its name, members and approval belong to the Organization Service.
    organization_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX organization_report_organization_idx ON organization_report (organization_id, created_at);
