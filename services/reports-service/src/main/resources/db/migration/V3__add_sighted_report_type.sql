ALTER TABLE reports DROP CONSTRAINT reports_type_check;

ALTER TABLE reports
    ADD CONSTRAINT reports_type_check
        CHECK (type IN ('LOST', 'SIGHTED', 'FOUND', 'ADOPTION'));
