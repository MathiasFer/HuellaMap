ALTER TABLE source_coverage ADD COLUMN history_gap boolean NOT NULL DEFAULT false;

-- Prior coverage stored only endpoints. A fresh isolated replay is required to establish continuity.
UPDATE source_coverage SET history_gap = true;
