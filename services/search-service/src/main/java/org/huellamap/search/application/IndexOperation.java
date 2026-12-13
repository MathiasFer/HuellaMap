package org.huellamap.search.application;

import org.huellamap.search.domain.ReportDocument;

import java.util.Objects;
import java.util.UUID;

/**
 * A change the ledger has accepted and that still has to reach Elasticsearch. It is stored in
 * the same transaction as the ledger, so the index can always be brought up to date after a
 * crash, and it is always applied with its external version.
 *
 * @param document the public document, or {@code null} to delete it
 */
public record IndexOperation(ProjectionTarget target, UUID reportId, long version, ReportDocument document,
                             UUID eventId) {

    public IndexOperation {
        Objects.requireNonNull(target, "target");
        Objects.requireNonNull(reportId, "reportId");
        Objects.requireNonNull(eventId, "eventId");
        if (version < 0) {
            throw new IllegalArgumentException("version cannot be negative.");
        }
        if (document != null && !document.id().equals(reportId)) {
            throw new IllegalArgumentException("The document belongs to another report.");
        }
    }

    public boolean isDelete() {
        return document == null;
    }
}
