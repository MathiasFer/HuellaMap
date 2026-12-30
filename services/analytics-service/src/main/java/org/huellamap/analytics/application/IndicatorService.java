package org.huellamap.analytics.application;

import org.huellamap.analytics.application.port.in.QueryIndicatorsUseCase;
import org.huellamap.analytics.application.port.out.IndicatorReader;
import org.huellamap.analytics.application.port.out.UnitOfWork;
import org.huellamap.analytics.domain.indicator.Dimension;
import org.huellamap.analytics.domain.indicator.Granularity;
import org.huellamap.analytics.domain.indicator.IndicatorQuery;
import org.huellamap.analytics.domain.indicator.Indicators.BucketCount;
import org.huellamap.analytics.domain.indicator.Indicators.BucketView;
import org.huellamap.analytics.domain.indicator.Indicators.CohortCounts;
import org.huellamap.analytics.domain.indicator.Indicators.DashboardView;
import org.huellamap.analytics.domain.indicator.Indicators.DataQuality;
import org.huellamap.analytics.domain.indicator.Indicators.DistributionView;
import org.huellamap.analytics.domain.indicator.Indicators.Privacy;
import org.huellamap.analytics.domain.indicator.Indicators.Published;
import org.huellamap.analytics.domain.indicator.Indicators.ResolutionTime;
import org.huellamap.analytics.domain.indicator.Indicators.ResolutionView;
import org.huellamap.analytics.domain.indicator.Indicators.StatusView;
import org.huellamap.analytics.domain.indicator.Indicators.SummaryView;
import org.huellamap.analytics.domain.indicator.Indicators.TrendPoint;
import org.huellamap.analytics.domain.indicator.Indicators.TrendPointView;
import org.huellamap.analytics.domain.indicator.Indicators.TrendView;
import org.huellamap.analytics.domain.indicator.PrivacyPolicy;

import java.time.Clock;
import java.time.DayOfWeek;
import java.time.Instant;
import java.time.LocalDate;
import java.time.temporal.TemporalAdjusters;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Function;

/**
 * Builds indicators from the projection and publishes them through the {@link PrivacyPolicy}.
 * Definitions:
 * <ul>
 *   <li><b>Cohort</b>: reports created in the range that match the filters, excluding reports an
 *       administrator removed. Every count and rate below is over the cohort.</li>
 *   <li><b>Declared resolution rate</b>: closures declared as REUNITED or ADOPTED divided by the
 *       cohort size. It is what publishers declared, not a verified recovery of the animal.</li>
 *   <li><b>Resolution time</b>: hours from creation to a declared resolution, over closures with a
 *       reliable time; withheld below a minimum sample (never below the minimum group size).</li>
 *   <li><b>Distribution</b>: share of the cohort per value; missing values count as UNKNOWN, and
 *       small localities are merged into OTHER_LOCALITIES.</li>
 * </ul>
 * Status and closure-reason figures are computed once per query and reused by the summary and the
 * distributions, so a value withheld in one place is withheld everywhere.
 */
public class IndicatorService implements QueryIndicatorsUseCase {
    private static final List<Dimension> DASHBOARD_DIMENSIONS =
            List.of(Dimension.TYPE, Dimension.SPECIES, Dimension.STATUS, Dimension.LOCALITY);
    private static final List<String> REASONS = List.of("REUNITED", "ADOPTED", "EXPIRED", Dimension.UNKNOWN);
    private static final List<String> STATUSES =
            List.of("ACTIVE", "EXPIRED_WITHOUT_CLOSURE", "VALIDITY_UNKNOWN", "CLOSED");

    private final IndicatorReader reader;
    private final UnitOfWork unitOfWork;
    private final Clock clock;
    private final PrivacyPolicy privacy;
    private final int minimumResolutionSample;

    public IndicatorService(IndicatorReader reader, UnitOfWork unitOfWork, Clock clock, PrivacyPolicy privacy,
                            int minimumResolutionSample) {
        this.reader = reader;
        this.unitOfWork = unitOfWork;
        this.clock = clock;
        this.privacy = privacy;
        this.minimumResolutionSample = Math.max(minimumResolutionSample, privacy.minimumGroupSize());
    }

    @Override
    public Published<SummaryView> summary(IndicatorQuery query) {
        return unitOfWork.read(() -> publish(query, Build::summary));
    }

    @Override
    public Published<DistributionView> distribution(IndicatorQuery query, Dimension dimension) {
        return unitOfWork.read(() -> publish(query, build -> build.distribution(dimension)));
    }

    @Override
    public Published<TrendView> trend(IndicatorQuery query, Granularity granularity) {
        granularity.check(query);
        return unitOfWork.read(() -> publish(query, build -> build.trend(granularity)));
    }

    @Override
    public Published<DashboardView> dashboard(IndicatorQuery query, Granularity granularity) {
        granularity.check(query);
        return unitOfWork.read(() -> publish(query, build -> new DashboardView(build.summary(),
                DASHBOARD_DIMENSIONS.stream().map(build::distribution).toList(), build.trend(granularity))));
    }

    /** Rules 1 and 2 decide whether anything is published; rule 3 applies inside the result. */
    private <T> Published<T> publish(IndicatorQuery query, Function<Build, T> content) {
        DataQuality quality = reader.dataQuality();
        Instant now = clock.instant();
        CohortCounts counts = reader.counts(query, now);
        if (!privacy.allows(counts.total(), reader.monthlyCounts(query.withBroaderFilters()))) {
            return new Published<>(new Privacy(true, privacy.minimumGroupSize(), 0), quality, null);
        }
        Build build = new Build(query, counts, now);
        T data = content.apply(build);
        return new Published<>(new Privacy(false, privacy.minimumGroupSize(), build.withheld), quality, data);
    }

    /** One query's published figures; counts how many values it withheld. */
    private final class Build {
        private final IndicatorQuery query;
        private final CohortCounts counts;
        private final Instant now;
        private StatusView status;
        private Map<String, Long> reasons;
        private SummaryView summary;
        private ResolutionView resolution;
        private int withheld;

        private Build(IndicatorQuery query, CohortCounts counts, Instant now) {
            this.query = query;
            this.counts = counts;
            this.now = now;
        }

        private List<Long> suppress(List<Long> values) {
            List<Long> published = privacy.suppress(values);
            withheld += (int) published.stream().filter(java.util.Objects::isNull).count();
            return published;
        }

        /**
         * Withholds every non-zero value of a group whose total is withheld: published parts would
         * add up to that total and reveal it, and with it the values withheld next to it.
         */
        private List<Long> withholdAll(List<Long> values) {
            List<Long> published = new ArrayList<>();
            for (Long value : values) {
                if (value == null || value != 0) {
                    published.add(null);
                    withheld++;
                } else {
                    published.add(0L);
                }
            }
            return published;
        }

        private Long single(long value) {
            Long published = privacy.single(value);
            if (published == null) {
                withheld++;
            }
            return published;
        }

        private StatusView status() {
            if (status == null) {
                List<Long> values = suppress(List.of(counts.active(), counts.expiredWithoutClosure(),
                        counts.validityUnknown(), counts.closed()));
                status = new StatusView(values.get(0), values.get(1), values.get(2), values.get(3));
                // Closure reasons add up to status.closed: if closed is withheld, so are they.
                List<Long> rawReasons = REASONS.stream()
                        .map(reason -> counts.closedByReason().getOrDefault(reason, 0L)).toList();
                List<Long> byReason = status.closed() == null ? withholdAll(rawReasons) : suppress(rawReasons);
                reasons = new LinkedHashMap<>();
                for (int i = 0; i < REASONS.size(); i++) {
                    reasons.put(REASONS.get(i), byReason.get(i));
                }
            }
            return status;
        }

        SummaryView summary() {
            if (summary != null) {
                return summary;
            }
            StatusView statusView = status();
            Long declared = declaredResolutions();
            Double rate = declared == null || counts.total() == 0 ? null : round((double) declared / counts.total(), 4);
            summary = new SummaryView(counts.total(), statusView, reasons, single(counts.removedByModeration()),
                    declared, rate, resolution());
            return summary;
        }

        /** REUNITED + ADOPTED, derived only from published values, so it cannot reveal a withheld one. */
        private Long declaredResolutions() {
            status();
            Long reunited = reasons.get("REUNITED");
            Long adopted = reasons.get("ADOPTED");
            return reunited == null || adopted == null ? null : reunited + adopted;
        }

        private ResolutionView resolution() {
            if (resolution == null) {
                ResolutionTime time = reader.resolutionTime(query, minimumResolutionSample);
                // sampleSize + resolutionsWithoutTime = REUNITED + ADOPTED: if that sum is withheld,
                // publishing both parts would reveal it, and with it the withheld closure reason.
                List<Long> raw = List.of(time.sampleSize(), time.resolutionsWithoutTime());
                List<Long> split = declaredResolutions() == null ? withholdAll(raw) : suppress(raw);
                resolution = new ResolutionView(split.get(0), split.get(1), minimumResolutionSample,
                        time.medianHours(), time.p90Hours());
            }
            return resolution;
        }

        DistributionView distribution(Dimension dimension) {
            return switch (dimension) {
                case STATUS -> {
                    StatusView s = status();
                    // A withheld value is null, which List.of refuses.
                    yield view(dimension, counts.total(), STATUSES,
                            Arrays.asList(s.active(), s.expiredWithoutClosure(), s.validityUnknown(), s.closed()));
                }
                case CLOSURE_REASON -> {
                    status();
                    yield view(dimension, status.closed(), new ArrayList<>(reasons.keySet()),
                            new ArrayList<>(reasons.values()));
                }
                default -> {
                    List<BucketCount> raw = reader.distribution(query, dimension, now);
                    if (dimension == Dimension.LOCALITY) {
                        raw = mergeSmallLocalities(raw);
                    }
                    List<BucketCount> sorted = raw.stream()
                            .sorted(Comparator.comparingLong(BucketCount::count).reversed()
                                    .thenComparing(BucketCount::key))
                            .toList();
                    long total = sorted.stream().mapToLong(BucketCount::count).sum();
                    yield view(dimension, total, sorted.stream().map(BucketCount::key).toList(),
                            suppress(sorted.stream().map(BucketCount::count).toList()));
                }
            };
        }

        private DistributionView view(Dimension dimension, Long total, List<String> keys, List<Long> values) {
            List<BucketView> buckets = new ArrayList<>();
            for (int i = 0; i < keys.size(); i++) {
                Long value = values.get(i);
                Double percentage = value == null || total == null ? null
                        : total == 0 ? 0.0 : round(100.0 * value / total, 1);
                buckets.add(new BucketView(keys.get(i), value, percentage));
            }
            return new DistributionView(dimension, total, buckets);
        }

        /**
         * Localities are free text in Reports. A locality with very few reports may single out a
         * household, so localities below the minimum group size are merged and never named.
         */
        private List<BucketCount> mergeSmallLocalities(List<BucketCount> raw) {
            List<BucketCount> kept = new ArrayList<>();
            long merged = 0;
            for (BucketCount count : raw) {
                if (!Dimension.UNKNOWN.equals(count.key()) && count.count() < privacy.minimumGroupSize()) {
                    merged += count.count();
                } else {
                    kept.add(count);
                }
            }
            if (merged > 0) {
                kept.add(new BucketCount(Dimension.OTHER_LOCALITIES, merged));
            }
            return kept;
        }

        TrendView trend(Granularity granularity) {
            Map<LocalDate, TrendPoint> found = new HashMap<>();
            reader.trend(query, granularity).forEach(point -> found.put(point.periodStart(), point));
            List<TrendPoint> points = new ArrayList<>();
            for (LocalDate period = periodStart(query.from(), granularity); !period.isAfter(query.to());
                 period = next(period, granularity)) {
                points.add(found.getOrDefault(period, new TrendPoint(period, 0, 0)));
            }
            List<Long> created = suppress(points.stream().map(TrendPoint::created).toList());
            // The resolution points add up to (at most) sampleSize: withheld together with it.
            List<Long> rawResolved = points.stream().map(TrendPoint::declaredResolutions).toList();
            List<Long> resolved = resolution().sampleSize() == null ? withholdAll(rawResolved) : suppress(rawResolved);
            List<TrendPointView> views = new ArrayList<>();
            for (int i = 0; i < points.size(); i++) {
                views.add(new TrendPointView(points.get(i).periodStart(), created.get(i), resolved.get(i)));
            }
            return new TrendView(granularity, views, resolution().resolutionsWithoutTime());
        }
    }

    static LocalDate periodStart(LocalDate date, Granularity granularity) {
        return switch (granularity) {
            case DAY -> date;
            case WEEK -> date.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY));
            case MONTH -> date.withDayOfMonth(1);
        };
    }

    private static LocalDate next(LocalDate period, Granularity granularity) {
        return switch (granularity) {
            case DAY -> period.plusDays(1);
            case WEEK -> period.plusWeeks(1);
            case MONTH -> period.plusMonths(1);
        };
    }

    private static double round(double value, int decimals) {
        double factor = Math.pow(10, decimals);
        return Math.round(value * factor) / factor;
    }
}
