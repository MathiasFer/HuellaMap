package org.huellamap.analytics.application.port.out;

import org.huellamap.analytics.domain.indicator.Dimension;
import org.huellamap.analytics.domain.indicator.Granularity;
import org.huellamap.analytics.domain.indicator.IndicatorQuery;
import org.huellamap.analytics.domain.indicator.Indicators.BucketCount;
import org.huellamap.analytics.domain.indicator.Indicators.CohortCounts;
import org.huellamap.analytics.domain.indicator.Indicators.DataQuality;
import org.huellamap.analytics.domain.indicator.Indicators.ResolutionTime;
import org.huellamap.analytics.domain.indicator.Indicators.TrendPoint;

import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;

/** Aggregations over the per-report projection (raw: the privacy policy is applied by the caller). */
public interface IndicatorReader {

    CohortCounts counts(IndicatorQuery query, Instant now);

    List<BucketCount> distribution(IndicatorQuery query, Dimension dimension, Instant now);

    /** Median and 90th percentile are null when the sample is smaller than {@code minimumSample}. */
    ResolutionTime resolutionTime(IndicatorQuery query, int minimumSample);

    /** Only periods with data; the caller fills the gaps. */
    List<TrendPoint> trend(IndicatorQuery query, Granularity granularity);

    /**
     * For each creation month of the window with any classified report, the number of reports
     * (removed ones included) selected by each query, in the order given.
     */
    Map<LocalDate, long[]> monthlyCounts(List<IndicatorQuery> queries);

    DataQuality dataQuality();

    /** What every indicator request reads before the privacy decision. */
    record Snapshot(DataQuality quality, CohortCounts counts, Map<LocalDate, long[]> monthlyCounts) {
    }

    /**
     * {@link #dataQuality()}, {@link #counts} of {@code query} and {@link #monthlyCounts} of
     * {@code broader}. An implementation may read them together, with the same results.
     */
    default Snapshot snapshot(IndicatorQuery query, List<IndicatorQuery> broader, Instant now) {
        return new Snapshot(dataQuality(), counts(query, now), monthlyCounts(broader));
    }
}
