package org.huellamap.analytics.application;

import org.huellamap.analytics.application.port.out.IndicatorReader;
import org.huellamap.analytics.application.port.out.UnitOfWork;
import org.huellamap.analytics.domain.indicator.Dimension;
import org.huellamap.analytics.domain.indicator.Granularity;
import org.huellamap.analytics.domain.indicator.IndicatorQuery;
import org.huellamap.analytics.domain.indicator.Indicators.BucketCount;
import org.huellamap.analytics.domain.indicator.Indicators.BucketView;
import org.huellamap.analytics.domain.indicator.Indicators.CohortCounts;
import org.huellamap.analytics.domain.indicator.Indicators.DataQuality;
import org.huellamap.analytics.domain.indicator.Indicators.DistributionView;
import org.huellamap.analytics.domain.indicator.Indicators.Published;
import org.huellamap.analytics.domain.indicator.Indicators.ResolutionTime;
import org.huellamap.analytics.domain.indicator.Indicators.SummaryView;
import org.huellamap.analytics.domain.indicator.Indicators.TrendPoint;
import org.huellamap.analytics.domain.indicator.Indicators.TrendPointView;
import org.huellamap.analytics.domain.indicator.Indicators.TrendView;
import org.huellamap.analytics.domain.indicator.InvalidIndicatorQueryException;
import org.huellamap.analytics.domain.indicator.PrivacyPolicy;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.YearMonth;
import java.time.ZoneOffset;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class IndicatorServiceTest {
    private static final IndicatorQuery QUERY =
            IndicatorQuery.months(YearMonth.of(2026, 11), YearMonth.of(2026, 11), null, null, null);

    private final FakeReader reader = new FakeReader();
    private final IndicatorService service = new IndicatorService(reader, new DirectUnitOfWork(),
            Clock.fixed(Instant.parse("2026-12-01T00:00:00Z"), ZoneOffset.UTC), new PrivacyPolicy(5), 5);

    @Test
    void declaredResolutionRateIsReunitedAndAdoptedOverTheCohort() {
        reader.cohort(40, new CohortCounts(40, 12, 6, 0,
                Map.of("REUNITED", 10L, "ADOPTED", 5L, "EXPIRED", 7L, "UNKNOWN", 0L), 0));

        SummaryView summary = service.summary(QUERY).data();

        assertThat(summary.declaredResolutions()).isEqualTo(15);
        assertThat(summary.declaredResolutionRate()).isEqualTo(0.375);
        assertThat(summary.status().closed()).isEqualTo(22);
    }

    @Test
    void aCohortBelowTheMinimumIsSuppressedWithoutRevealingItsSize() {
        reader.cohort(3, new CohortCounts(3, 3, 0, 0, Map.of(), 0));

        Published<SummaryView> result = service.summary(QUERY);

        assertThat(result.privacy().suppressed()).isTrue();
        assertThat(result.data()).isNull();
        assertThat(result.dataQuality()).isNotNull();
    }

    @Test
    void smallCountsAreWithheldConsistentlyAndRatesAreNeverDerivedFromThem() {
        reader.cohort(30, new CohortCounts(30, 20, 0, 0,
                Map.of("REUNITED", 3L, "ADOPTED", 6L, "EXPIRED", 1L, "UNKNOWN", 0L), 2));

        Published<SummaryView> result = service.summary(QUERY);
        SummaryView summary = result.data();

        assertThat(summary.closuresByReason()).containsEntry("REUNITED", null).containsEntry("EXPIRED", null)
                .containsEntry("ADOPTED", 6L);
        assertThat(summary.declaredResolutions()).isNull();
        assertThat(summary.declaredResolutionRate()).isNull();
        assertThat(summary.removedByModeration()).isNull();
        assertThat(result.privacy().withheldValues()).isGreaterThanOrEqualTo(3);
        // The closure-reason distribution shows the same withheld values as the summary.
        DistributionView reasons = service.distribution(QUERY, Dimension.CLOSURE_REASON).data();
        assertThat(reasons.buckets()).extracting(BucketView::count).containsExactly(null, 6L, null, 0L);
    }

    @Test
    void theStatusDistributionAndTheDashboardShowWithheldValues() {
        // Closed 2 is withheld, and active is its complement.
        reader.cohort(40, new CohortCounts(40, 38, 0, 0,
                Map.of("REUNITED", 2L, "ADOPTED", 0L, "EXPIRED", 0L, "UNKNOWN", 0L), 0));

        DistributionView status = service.distribution(QUERY, Dimension.STATUS).data();

        assertThat(status.buckets()).extracting(BucketView::count).containsExactly(null, 0L, 0L, null);
        assertThat(service.dashboard(QUERY, Granularity.WEEK).data().distributions()).contains(status);
    }

    @Test
    void reasonsAreWithheldWhenTheirClosedTotalIsWithheldAsAComplement() {
        // Expired 3 is withheld; closed 10 is its complement. Reasons 5 + 5 would give closed back,
        // and then expired = 63 - 50 - 10.
        reader.cohort(63, new CohortCounts(63, 50, 3, 0,
                Map.of("REUNITED", 5L, "ADOPTED", 5L, "EXPIRED", 0L, "UNKNOWN", 0L), 0));

        SummaryView summary = service.summary(QUERY).data();

        assertThat(summary.status().expiredWithoutClosure()).isNull();
        assertThat(summary.status().closed()).isNull();
        assertThat(summary.closuresByReason()).containsEntry("REUNITED", null).containsEntry("ADOPTED", null)
                .containsEntry("EXPIRED", 0L);
        assertThat(summary.declaredResolutions()).isNull();
    }

    @Test
    void resolutionSplitAndTrendAreWithheldWhenTheDeclaredTotalIsWithheld() {
        // REUNITED 2 is withheld; sample + withoutTime would add up to REUNITED + ADOPTED.
        reader.cohort(40, new CohortCounts(40, 20, 0, 0,
                Map.of("REUNITED", 2L, "ADOPTED", 10L, "EXPIRED", 8L, "UNKNOWN", 0L), 0));
        reader.sample = 7;
        reader.withoutTime = 5;
        reader.points = List.of(new TrendPoint(LocalDate.of(2026, 11, 2), 40, 7));

        SummaryView summary = service.summary(QUERY).data();
        TrendView trend = service.trend(QUERY, Granularity.WEEK).data();

        assertThat(summary.declaredResolutions()).isNull();
        assertThat(summary.resolutionTime().sampleSize()).isNull();
        assertThat(summary.resolutionTime().resolutionsWithoutTime()).isNull();
        assertThat(trend.points()).extracting(TrendPointView::declaredResolutions).containsOnly(null, 0L)
                .doesNotContain(7L);
        assertThat(trend.resolutionsWithoutTime()).isNull();
    }

    @Test
    void smallLocalitiesAreMergedAndNeverNamedAndASmallMergedGroupIsWithheld() {
        reader.cohort(26, new CohortCounts(26, 26, 0, 0, Map.of(), 0));
        reader.buckets = List.of(new BucketCount("Iñaquito", 10), new BucketCount("Tumbaco", 2),
                new BucketCount("Pifo", 1), new BucketCount(Dimension.UNKNOWN, 6), new BucketCount("Cumbayá", 7));

        DistributionView distribution = service.distribution(QUERY, Dimension.LOCALITY).data();

        assertThat(distribution.total()).isEqualTo(26);
        assertThat(distribution.buckets()).extracting(BucketView::key)
                .containsExactly("Iñaquito", "Cumbayá", Dimension.UNKNOWN, Dimension.OTHER_LOCALITIES)
                .doesNotContain("Tumbaco", "Pifo");
        // OTHER_LOCALITIES (3) is withheld, and the smallest other (UNKNOWN, 6) with it.
        assertThat(distribution.buckets()).extracting(BucketView::count).containsExactly(10L, 7L, null, null);
        assertThat(distribution.buckets().get(0).percentage()).isEqualTo(38.5);
    }

    @Test
    void trendHasOnePointPerPeriodAndWithholdsSmallPeriods() {
        IndicatorQuery months = IndicatorQuery.months(YearMonth.of(2026, 9), YearMonth.of(2026, 11), null, null, null);
        reader.cohort(30, new CohortCounts(30, 30, 0, 0, Map.of(), 0));
        reader.points = List.of(new TrendPoint(LocalDate.of(2026, 9, 1), 12, 0),
                new TrendPoint(LocalDate.of(2026, 10, 1), 15, 2), new TrendPoint(LocalDate.of(2026, 11, 1), 3, 6));

        TrendView trend = service.trend(months, Granularity.MONTH).data();

        assertThat(trend.points()).extracting(TrendPointView::periodStart).containsExactly(
                LocalDate.of(2026, 9, 1), LocalDate.of(2026, 10, 1), LocalDate.of(2026, 11, 1));
        assertThat(trend.points()).extracting(TrendPointView::created).containsExactly(null, 15L, null);
        assertThat(trend.points()).extracting(TrendPointView::declaredResolutions).containsExactly(0L, null, null);
    }

    @Test
    void weeklyTrendStartsOnMonday() {
        reader.cohort(10, new CohortCounts(10, 10, 0, 0, Map.of(), 0));

        TrendView trend = service.trend(QUERY, Granularity.WEEK).data();

        assertThat(trend.points().get(0).periodStart()).isEqualTo(LocalDate.of(2026, 10, 26));
        assertThat(trend.points()).hasSize(6);
    }

    @Test
    void dailyTrendIsLimitedToAboutAYear() {
        IndicatorQuery twoYears = IndicatorQuery.months(YearMonth.of(2024, 1), YearMonth.of(2025, 12), null, null, null);

        assertThatThrownBy(() -> service.trend(twoYears, Granularity.DAY))
                .isInstanceOfSatisfying(InvalidIndicatorQueryException.class,
                        e -> assertThat(e.reason()).isEqualTo(InvalidIndicatorQueryException.Reason.GRANULARITY_TOO_FINE));
    }

    @Test
    void resolutionTimeNeedsAtLeastTheMinimumGroupSize() {
        IndicatorService strict = new IndicatorService(reader, new DirectUnitOfWork(), Clock.systemUTC(),
                new PrivacyPolicy(10), 5);
        reader.cohort(20, new CohortCounts(20, 20, 0, 0, Map.of(), 0));

        assertThat(strict.summary(QUERY).data().resolutionTime().minimumSample()).isEqualTo(10);
    }

    @Test
    void dashboardReadsEverythingInOneSnapshot() {
        reader.cohort(10, new CohortCounts(10, 10, 0, 0, Map.of(), 0));
        DirectUnitOfWork unitOfWork = new DirectUnitOfWork();
        IndicatorService counted = new IndicatorService(reader, unitOfWork, Clock.systemUTC(), new PrivacyPolicy(5), 5);

        counted.dashboard(QUERY, Granularity.WEEK);

        assertThat(unitOfWork.reads).isEqualTo(1);
    }

    private static final class DirectUnitOfWork implements UnitOfWork {
        int reads;

        @Override
        public <T> T execute(Supplier<T> work) {
            return work.get();
        }

        @Override
        public <T> T read(Supplier<T> work) {
            reads++;
            return work.get();
        }
    }

    private static final class FakeReader implements IndicatorReader {
        CohortCounts counts = new CohortCounts(0, 0, 0, 0, Map.of(), 0);
        long monthly;
        long sample;
        long withoutTime;
        List<BucketCount> buckets = List.of();
        List<TrendPoint> points = List.of();

        void cohort(long monthTotal, CohortCounts counts) {
            this.monthly = monthTotal;
            this.counts = counts;
        }

        @Override
        public CohortCounts counts(IndicatorQuery query, Instant now) {
            return counts;
        }

        @Override
        public List<BucketCount> distribution(IndicatorQuery query, Dimension dimension, Instant now) {
            return buckets;
        }

        @Override
        public ResolutionTime resolutionTime(IndicatorQuery query, int minimumSample) {
            return new ResolutionTime(sample, withoutTime, null, null, minimumSample);
        }

        @Override
        public List<TrendPoint> trend(IndicatorQuery query, Granularity granularity) {
            return points;
        }

        @Override
        public Map<LocalDate, long[]> monthlyCounts(List<IndicatorQuery> queries) {
            Map<LocalDate, long[]> months = new HashMap<>();
            long[] values = new long[queries.size()];
            Arrays.fill(values, monthly);
            months.put(queries.get(0).from(), values);
            return months;
        }

        @Override
        public DataQuality dataQuality() {
            return new DataQuality(0, 0, 0, 0, List.of(), null, false);
        }
    }
}
