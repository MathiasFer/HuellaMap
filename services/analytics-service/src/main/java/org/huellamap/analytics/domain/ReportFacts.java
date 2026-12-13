package org.huellamap.analytics.domain;

import java.util.Objects;
import java.util.UUID;

/**
 * The analytics projection of one report: its current classification and lifecycle, each with the
 * aggregate version it was taken from (null for a payload schema 1 source, which has no version).
 *
 * <p>Keeping one row per report, instead of incremental counters, makes a category change move
 * the report from one group to the other by construction: the row is overwritten, and every
 * indicator is a query over the rows.
 */
public record ReportFacts(
        UUID reportId,
        ReportAttributes attributes,
        Long attributesVersion,
        Lifecycle lifecycle,
        Long lifecycleVersion) {

    public ReportFacts {
        Objects.requireNonNull(reportId, "reportId");
    }

    public static ReportFacts empty(UUID reportId) {
        return new ReportFacts(reportId, null, null, null, null);
    }

    public boolean isEmpty() {
        return attributes == null && lifecycle == null;
    }

    ReportFacts withAttributes(ReportAttributes value, Long version) {
        return new ReportFacts(reportId, value, version, lifecycle, lifecycleVersion);
    }

    ReportFacts withLifecycle(Lifecycle value, Long version) {
        return new ReportFacts(reportId, attributes, attributesVersion, value, version);
    }
}
