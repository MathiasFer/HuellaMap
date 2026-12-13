package org.huellamap.analytics.domain;

import java.util.Objects;
import java.util.UUID;

/**
 * A Reports event reduced to what Analytics uses.
 *
 * @param aggregateVersion the report version after the change (schema 2); null for schema 1
 * @param attributes       null when the event carries no classification (closures, schema 1 updates)
 * @param lifecycle        null when the event says nothing about the status
 */
public record ReportEvent(
        UUID eventId,
        UUID reportId,
        String eventType,
        int schemaVersion,
        Long aggregateVersion,
        ReportAttributes attributes,
        Lifecycle lifecycle) {

    public ReportEvent {
        Objects.requireNonNull(eventId, "eventId");
        Objects.requireNonNull(reportId, "reportId");
        Objects.requireNonNull(eventType, "eventType");
        if (aggregateVersion != null && aggregateVersion < 0) {
            throw new IllegalArgumentException("aggregateVersion must not be negative.");
        }
    }

    public boolean isVersioned() {
        return aggregateVersion != null;
    }

    public boolean carriesFacts() {
        return attributes != null || lifecycle != null;
    }
}
