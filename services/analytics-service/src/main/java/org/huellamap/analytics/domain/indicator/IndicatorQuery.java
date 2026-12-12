package org.huellamap.analytics.domain.indicator;

import org.huellamap.analytics.domain.ReportType;
import org.huellamap.analytics.domain.Species;
import org.huellamap.analytics.domain.TextFolding;

import java.time.LocalDate;
import java.time.YearMonth;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

/**
 * Selects the cohort of reports an indicator describes: reports <b>created</b> in whole calendar
 * months from {@code from} (first day of a month) to {@code to} (last day of a month), in the
 * service time zone, optionally restricted to one type, one species and one locality. Reports
 * removed by moderation are never part of a cohort.
 *
 * <p>Whole months and single-valued filters are a privacy rule (see {@link PrivacyPolicy}): they
 * keep every query a union of month cells, so that the difference between two allowed queries can
 * be checked to contain no fewer reports than the minimum group size.
 */
public record IndicatorQuery(LocalDate from, LocalDate to, ReportType type, Species species, String locality) {
    public static final int MAX_RANGE_DAYS = 3 * 366;

    public IndicatorQuery {
        Objects.requireNonNull(from, "from");
        Objects.requireNonNull(to, "to");
        if (from.isAfter(to)) {
            throw new InvalidIndicatorQueryException(InvalidIndicatorQueryException.Reason.RANGE_ORDER,
                    "'from' must not be after 'to'.");
        }
        if (from.getDayOfMonth() != 1 || !to.equals(YearMonth.from(to).atEndOfMonth())) {
            throw new InvalidIndicatorQueryException(InvalidIndicatorQueryException.Reason.WHOLE_MONTHS,
                    "'from' must be the first and 'to' the last day of a month.");
        }
        if (ChronoUnit.DAYS.between(from, to) + 1 > MAX_RANGE_DAYS) {
            throw new InvalidIndicatorQueryException(InvalidIndicatorQueryException.Reason.RANGE_TOO_LONG,
                    "The date range is limited to " + MAX_RANGE_DAYS + " days.");
        }
        locality = TextFolding.clean(locality);
        if (locality != null && locality.length() > 100) {
            throw new InvalidIndicatorQueryException(InvalidIndicatorQueryException.Reason.LOCALITY_TOO_LONG,
                    "'locality' is limited to 100 characters.");
        }
    }

    /** The whole months from {@code from} to {@code to}. */
    public static IndicatorQuery months(YearMonth first, YearMonth last, ReportType type, Species species,
                                        String locality) {
        return new IndicatorQuery(first.atDay(1), last.atEndOfMonth(), type, species, locality);
    }

    /** Case and accent insensitive key matched against the stored locality key. */
    public String localityKey() {
        return TextFolding.fold(locality);
    }

    public long days() {
        return ChronoUnit.DAYS.between(from, to) + 1;
    }

    public boolean filtered() {
        return type != null || species != null || locality != null;
    }

    /**
     * This query and every query obtained by dropping some of its filters, this query first.
     * They are the queries a difference attack would compare it with.
     */
    public List<IndicatorQuery> withBroaderFilters() {
        List<IndicatorQuery> queries = new ArrayList<>();
        for (int mask = 0; mask < 8; mask++) {
            boolean dropType = (mask & 1) != 0;
            boolean dropSpecies = (mask & 2) != 0;
            boolean dropLocality = (mask & 4) != 0;
            if ((dropType && type == null) || (dropSpecies && species == null) || (dropLocality && locality == null)) {
                continue;
            }
            queries.add(new IndicatorQuery(from, to, dropType ? null : type, dropSpecies ? null : species,
                    dropLocality ? null : locality));
        }
        return queries;
    }
}
