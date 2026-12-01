ALTER TABLE reports
    ALTER COLUMN location DROP NOT NULL,
    ALTER COLUMN location_accuracy_meters DROP NOT NULL;

ALTER TABLE reports
    ADD CONSTRAINT reports_location_pair_check
        CHECK ((location IS NULL) = (location_accuracy_meters IS NULL));
