package org.huellamap.map.domain;

import java.util.Objects;
import java.util.UUID;

/**
 * A Reports domain event in the terms of the map.
 *
 * @param version the report version, or null for schema 1 closures, which carry none
 */
public record ReportEvent(UUID eventId, UUID reportId, String eventType, Long version, Change change) {
    public static final String SNAPSHOT = "ReportSnapshot";

    public ReportEvent {
        Objects.requireNonNull(eventId, "eventId");
        Objects.requireNonNull(reportId, "reportId");
        Objects.requireNonNull(change, "change");
        if (version == null && change instanceof Publish) {
            throw new IllegalArgumentException("A published state requires a version.");
        }
    }

    /** A republication of the current state by a Reports backfill. */
    public boolean isSnapshot() {
        return SNAPSHOT.equals(eventType);
    }

    public sealed interface Change permits Publish, Remove, Ignore {
    }

    /** The report is published with this state. */
    public record Publish(MapReport report) implements Change {
    }

    /** The report was closed or withdrawn. */
    public record Remove() implements Change {
    }

    /** Nothing to project: unknown event types and schema 1 events without report state. */
    public record Ignore() implements Change {
    }
}
