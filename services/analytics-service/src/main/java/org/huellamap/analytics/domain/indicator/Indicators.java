package org.huellamap.analytics.domain.indicator;

import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;

/**
 * Indicator types. Counts are of reports, never of people. The first group is what the projection
 * holds (raw, internal); the {@code *View} records are what may be published after the
 * {@link PrivacyPolicy}: a null count is a value withheld because it describes too few reports.
 */
public final class Indicators {
    private Indicators() {
    }

    // ---- Raw, read from the projection --------------------------------------------------------

    /**
     * @param total               reports in the cohort (created in range, matching filters, not removed)
     * @param active              published and still valid at query time
     * @param expiredWithoutClosure published but past their validity date, never closed by the publisher
     * @param validityUnknown     published, schema 1 data without a validity date
     * @param closedByReason      closed reports by declared reason (REUNITED, ADOPTED, EXPIRED, UNKNOWN)
     * @param removedByModeration reports of the same selection that an administrator removed (not in total)
     */
    public record CohortCounts(long total, long active, long expiredWithoutClosure, long validityUnknown,
                               Map<String, Long> closedByReason, long removedByModeration) {
        public long closed() {
            return closedByReason.values().stream().mapToLong(Long::longValue).sum();
        }

        /** Closures the publisher declared as a reunion or an adoption. Not verified by HuellaMap. */
        public long declaredResolutions() {
            return closedByReason.getOrDefault("REUNITED", 0L) + closedByReason.getOrDefault("ADOPTED", 0L);
        }
    }

    /** Declared resolutions of the cohort with and without a reliable closure time. */
    public record ResolutionTime(long sampleSize, long resolutionsWithoutTime, Double medianHours, Double p90Hours,
                                 int minimumSample) {
    }

    public record BucketCount(String key, long count) {
    }

    /**
     * @param created             reports of the cohort created in the period
     * @param declaredResolutions declared reunions/adoptions of the cohort whose closure time falls
     *                            in the period (only closures with a reliable time are placed)
     */
    public record TrendPoint(LocalDate periodStart, long created, long declaredResolutions) {
    }

    public record PartitionCoverage(String topic, int partition, long firstOffset, long lastOffset,
                                    boolean fromBeginning) {
    }

    /**
     * How complete the projection is, independent of the query. Two separate questions:
     * <ul>
     *   <li><b>History</b>: did the projection start at offset 0 of every partition? If not,
     *       older reports were never seen (Kafka retention) unless Reports republishes them.</li>
     *   <li><b>Current integrity</b>: are there quarantined events still waiting for repair?
     *       Each one may be a report, or a change of one, missing from the figures.</li>
     * </ul>
     *
     * @param fullDataReports      reports classified from schema 2 snapshots
     * @param minimalDataReports   reports classified from schema 1 events (no locality, sex, size, age)
     * @param unclassifiedReports  reports known only from a closure; excluded from every cohort
     * @param openQuarantine       rejected events not yet repaired or discarded
     */
    public record DataQuality(long fullDataReports, long minimalDataReports, long unclassifiedReports,
                              long openQuarantine, List<PartitionCoverage> coverage, Instant lastEventProcessedAt,
                               boolean sourceBoundaryVerified) {
        public boolean historyFromBeginning() {
            return sourceBoundaryVerified && !coverage.isEmpty() && coverage.stream().allMatch(PartitionCoverage::fromBeginning);
        }

        public boolean currentIntegrity() {
            return openQuarantine == 0;
        }

        /** Only a projection with its whole history and nothing pending is complete. */
        public boolean complete() {
            return historyFromBeginning() && currentIntegrity();
        }
    }

    // ---- Published -------------------------------------------------------------------------

    /**
     * @param suppressed       true when the whole result was withheld (data is then null)
     * @param withheldValues   individual values withheld inside a published result
     */
    public record Privacy(boolean suppressed, int minimumGroupSize, int withheldValues) {
    }

    /** A result after the privacy policy, with the projection's completeness. */
    public record Published<T>(Privacy privacy, DataQuality dataQuality, T data) {
    }

    public record StatusView(Long active, Long expiredWithoutClosure, Long validityUnknown, Long closed) {
    }

    public record ResolutionView(Long sampleSize, Long resolutionsWithoutTime, int minimumSample, Double medianHours,
                                 Double p90Hours) {
    }

    public record SummaryView(long total, StatusView status, Map<String, Long> closuresByReason,
                              Long removedByModeration, Long declaredResolutions, Double declaredResolutionRate,
                              ResolutionView resolutionTime) {
    }

    public record BucketView(String key, Long count, Double percentage) {
    }

    public record DistributionView(Dimension dimension, Long total, List<BucketView> buckets) {
    }

    public record TrendPointView(LocalDate periodStart, Long created, Long declaredResolutions) {
    }

    public record TrendView(Granularity granularity, List<TrendPointView> points, Long resolutionsWithoutTime) {
    }

    public record DashboardView(SummaryView summary, List<DistributionView> distributions, TrendView trend) {
    }
}
