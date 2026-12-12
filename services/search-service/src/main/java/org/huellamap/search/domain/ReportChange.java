package org.huellamap.search.domain;

import java.util.Objects;
import java.util.UUID;

/** The effect an incoming report event has on the search projection. */
public sealed interface ReportChange {
    String REMOVED_FINGERPRINT = "REMOVED";

    UUID reportId();

    /** Identifies the resulting projection content, to tell a duplicate from a conflict. */
    String fingerprint();

    /** Insert or replace the public document. */
    record Upsert(ReportDocument document) implements ReportChange {
        public Upsert {
            Objects.requireNonNull(document, "document");
        }

        @Override
        public UUID reportId() {
            return document.id();
        }

        @Override
        public String fingerprint() {
            return document.fingerprint();
        }
    }

    /**
     * Remove the document because the report is no longer published (closed, removed by an
     * administrator, or any future non-public status). Removal is ordered by version like any
     * other change: it is not assumed to be irreversible, so a later version can publish the
     * report again.
     */
    record Remove(UUID reportId) implements ReportChange {
        public Remove {
            Objects.requireNonNull(reportId, "reportId");
        }

        @Override
        public String fingerprint() {
            return REMOVED_FINGERPRINT;
        }
    }

    /** A valid event that cannot change the projection, kept for auditing and deduplication. */
    record Skip(UUID reportId, String reason) implements ReportChange {
        public Skip {
            Objects.requireNonNull(reportId, "reportId");
            Objects.requireNonNull(reason, "reason");
        }

        @Override
        public String fingerprint() {
            return "SKIP";
        }
    }
}
