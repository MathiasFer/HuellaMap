package org.huellamap.analytics.domain;

import java.time.Instant;
import java.util.Objects;

/**
 * Where a report is in its life. Some events only know part of it: a ReportClosed event carries
 * the reason but no closure time, while a snapshot of a closed report carries the time
 * ({@code updatedAt}) but no reason. Parts are merged when two events describe the same version.
 *
 * @param reason   why a report left PUBLISHED; null while published or when unknown
 * @param closedAt when it left PUBLISHED, only from a source that states it; never the event's
 *                 publication time, which is when the outbox sent it, not when the report closed
 */
public record Lifecycle(ReportStatus status, ClosureReason reason, Instant closedAt) {

    public Lifecycle {
        Objects.requireNonNull(status, "status");
        if (status == ReportStatus.PUBLISHED && (reason != null || closedAt != null)) {
            throw new IllegalArgumentException("A published report has no closure reason or time.");
        }
    }

    public static Lifecycle published() {
        return new Lifecycle(ReportStatus.PUBLISHED, null, null);
    }

    /** Reports maps the REMOVED reason to the REMOVED status and every other reason to CLOSED. */
    public static Lifecycle closedFor(ClosureReason reason) {
        Objects.requireNonNull(reason, "reason");
        return new Lifecycle(reason == ClosureReason.REMOVED ? ReportStatus.REMOVED : ReportStatus.CLOSED, reason, null);
    }

    /** True when both can describe the same state: same status and no contradicting detail. */
    public boolean compatibleWith(Lifecycle other) {
        return status == other.status
                && (reason == null || other.reason == null || reason == other.reason)
                && (closedAt == null || other.closedAt == null || closedAt.equals(other.closedAt));
    }

    /** Fills the parts this one is missing from a compatible description of the same state. */
    public Lifecycle merge(Lifecycle other) {
        return new Lifecycle(status, reason != null ? reason : other.reason,
                closedAt != null ? closedAt : other.closedAt);
    }
}
