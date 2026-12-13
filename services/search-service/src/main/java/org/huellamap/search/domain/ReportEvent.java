package org.huellamap.search.domain;

import java.time.Instant;
import java.util.Objects;
import java.util.UUID;

/**
 * A Reports domain event as Search understands it, after contract translation.
 *
 * @param aggregateVersion the Reports {@code reports.version} after the change, or {@code null}
 *                         for legacy (schema 1) events that do not carry it
 */
public record ReportEvent(
        UUID eventId,
        String eventType,
        Long aggregateVersion,
        Instant occurredAt,
        ReportChange change) {

    /** Republication of the current state of a report, proposed in contract v2. */
    public static final String SNAPSHOT_TYPE = "ReportSnapshot";

    public ReportEvent {
        Objects.requireNonNull(eventId, "eventId");
        Objects.requireNonNull(eventType, "eventType");
        Objects.requireNonNull(change, "change");
        if (aggregateVersion != null && aggregateVersion < 0) {
            throw new IllegalArgumentException("aggregateVersion cannot be negative.");
        }
        if (aggregateVersion == null && change instanceof ReportChange.Upsert) {
            throw new IllegalArgumentException("A document can only be indexed with its aggregate version.");
        }
    }

    public UUID reportId() {
        return change.reportId();
    }

    /** True when the event states the report's current state rather than a single change. */
    public boolean isRepublication() {
        return SNAPSHOT_TYPE.equals(eventType);
    }
}
