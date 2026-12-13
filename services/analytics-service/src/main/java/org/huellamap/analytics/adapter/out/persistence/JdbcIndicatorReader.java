package org.huellamap.analytics.adapter.out.persistence;

import org.huellamap.analytics.application.port.out.IndicatorReader;
import org.huellamap.analytics.adapter.in.kafka.KafkaHistoryBoundary;
import org.huellamap.analytics.domain.indicator.Dimension;
import org.huellamap.analytics.domain.indicator.Granularity;
import org.huellamap.analytics.domain.indicator.IndicatorQuery;
import org.huellamap.analytics.domain.indicator.Indicators.BucketCount;
import org.huellamap.analytics.domain.indicator.Indicators.CohortCounts;
import org.huellamap.analytics.domain.indicator.Indicators.DataQuality;
import org.huellamap.analytics.domain.indicator.Indicators.PartitionCoverage;
import org.huellamap.analytics.domain.indicator.Indicators.ResolutionTime;
import org.huellamap.analytics.domain.indicator.Indicators.TrendPoint;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;

import java.sql.Timestamp;
import java.time.Instant;
import java.time.LocalDate;
import java.time.DayOfWeek;
import java.time.ZoneId;
import java.time.temporal.TemporalAdjusters;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * Indicator queries. Only fixed SQL fragments are concatenated; every value is a bind parameter.
 * Dates are calendar days in the service time zone (America/Guayaquil by default).
 */
public class JdbcIndicatorReader implements IndicatorReader {
    private static final String NOT_REMOVED = "status IS DISTINCT FROM 'REMOVED'";
    private static final String DECLARED_RESOLUTION = "status = 'CLOSED' AND closure_reason IN ('REUNITED', 'ADOPTED')";

    private final NamedParameterJdbcTemplate jdbc;
    private final ZoneId zone;
    private final KafkaHistoryBoundary history;

    public JdbcIndicatorReader(NamedParameterJdbcTemplate jdbc, ZoneId zone, KafkaHistoryBoundary history) {
        this.jdbc = jdbc;
        this.zone = zone;
        this.history = history;
    }

    @Override
    public CohortCounts counts(IndicatorQuery query, Instant now) {
        MapSqlParameterSource params = new MapSqlParameterSource("now", Timestamp.from(now));
        String sql = "SELECT " + countsColumns("") + " FROM report_fact WHERE " + cohort(query, "created_at", params);
        return jdbc.queryForObject(sql, params, (rs, row) -> {
            long[] values = new long[COUNTS.size()];
            for (int i = 0; i < values.length; i++) {
                values[i] = rs.getLong(COUNTS.get(i));
            }
            return cohortCounts(values);
        });
    }

    /** Column aliases of {@link #countsColumns}, in order. */
    private static final List<String> COUNTS = List.of("total", "active", "expired", "validity_unknown", "reunited",
            "adopted", "expired_closure", "reason_unknown", "removed");

    /** The cohort counts; {@code filters} (may be empty) narrows every column. */
    private static String countsColumns(String filters) {
        String and = filters.isEmpty() ? "" : filters + " AND ";
        return """
                count(*) FILTER (WHERE %1$s%2$s) AS total,
                count(*) FILTER (WHERE %1$sstatus = 'PUBLISHED' AND valid_until > :now) AS active,
                count(*) FILTER (WHERE %1$sstatus = 'PUBLISHED' AND valid_until <= :now) AS expired,
                count(*) FILTER (WHERE %1$sstatus = 'PUBLISHED' AND valid_until IS NULL) AS validity_unknown,
                count(*) FILTER (WHERE %1$sstatus = 'CLOSED' AND closure_reason = 'REUNITED') AS reunited,
                count(*) FILTER (WHERE %1$sstatus = 'CLOSED' AND closure_reason = 'ADOPTED') AS adopted,
                count(*) FILTER (WHERE %1$sstatus = 'CLOSED' AND closure_reason = 'EXPIRED') AS expired_closure,
                count(*) FILTER (WHERE %1$sstatus = 'CLOSED' AND closure_reason IS NULL) AS reason_unknown,
                count(*) FILTER (WHERE %1$sstatus = 'REMOVED') AS removed""".formatted(and, NOT_REMOVED);
    }

    private static CohortCounts cohortCounts(long[] values) {
        Map<String, Long> closed = new LinkedHashMap<>();
        closed.put("REUNITED", values[4]);
        closed.put("ADOPTED", values[5]);
        closed.put("EXPIRED", values[6]);
        closed.put(Dimension.UNKNOWN, values[7]);
        return new CohortCounts(values[0], values[1], values[2], values[3], closed, values[8]);
    }

    /**
     * {@link #dataQuality()}, {@link #counts} and {@link #monthlyCounts} in one scan instead of
     * three: rows outside the window form the null group and only feed the data quality figures.
     */
    @Override
    public Snapshot snapshot(IndicatorQuery query, List<IndicatorQuery> broader, Instant now) {
        IndicatorQuery window = broader.get(0);
        if (!window.from().equals(query.from()) || !window.to().equals(query.to())) {
            throw new IllegalArgumentException("The broader queries must share the query's window.");
        }
        Periods months = periods(window.from(), window.to(), Granularity.MONTH);
        MapSqlParameterSource params = new MapSqlParameterSource("now", Timestamp.from(now))
                .addValue("monthBounds", months.bounds())
                .addValue("rangeStart", Timestamp.from(window.from().atStartOfDay(zone).toInstant()))
                .addValue("rangeEnd", Timestamp.from(window.to().plusDays(1).atStartOfDay(zone).toInstant()));
        StringBuilder columns = new StringBuilder();
        for (int i = 0; i < broader.size(); i++) {
            String filters = filters(broader.get(i), "_" + i, params);
            columns.append(", count(*)").append(filters.isEmpty() ? "" : " FILTER (WHERE " + filters + ")")
                    .append(" AS q").append(i);
        }
        String sql = "SELECT CASE WHEN report_type IS NOT NULL AND created_at >= :rangeStart AND created_at < :rangeEnd"
                + " THEN width_bucket(created_at, CAST(:monthBounds AS timestamptz[])) END AS month,"
                + " count(*) FILTER (WHERE data_level = 'FULL') AS full_data,"
                + " count(*) FILTER (WHERE data_level = 'MINIMAL') AS minimal_data,"
                + " count(*) FILTER (WHERE report_type IS NULL AND status IS NOT NULL) AS unclassified, "
                + countsColumns(filters(query, "", params)) + columns + " FROM report_fact GROUP BY 1";
        long[] levels = new long[3];
        long[] totals = new long[COUNTS.size()];
        Map<LocalDate, long[]> monthly = new HashMap<>();
        jdbc.query(sql, params, rs -> {
            levels[0] += rs.getLong("full_data");
            levels[1] += rs.getLong("minimal_data");
            levels[2] += rs.getLong("unclassified");
            int month = rs.getInt("month");
            if (rs.wasNull()) {
                return;
            }
            for (int i = 0; i < totals.length; i++) {
                totals[i] += rs.getLong(COUNTS.get(i));
            }
            long[] counts = new long[broader.size()];
            for (int i = 0; i < counts.length; i++) {
                counts[i] = rs.getLong("q" + i);
            }
            monthly.put(months.start(month), counts);
        });
        return new Snapshot(quality(levels), cohortCounts(totals), monthly);
    }

    /**
     * Calendar periods in the service time zone, as instants computed here with the same zone
     * rules as the query window; rows are bucketed with a binary search ({@code width_bucket})
     * instead of converting every row's time zone.
     */
    private record Periods(List<LocalDate> starts, String bounds) {
        LocalDate start(int bucket) {
            if (bucket < 1 || bucket > starts.size()) {
                throw new IllegalStateException("Row outside the query periods: bucket " + bucket);
            }
            return starts.get(bucket - 1);
        }
    }

    private Periods periods(LocalDate from, LocalDate to, Granularity granularity) {
        List<LocalDate> starts = new ArrayList<>();
        LocalDate period = switch (granularity) {
            case DAY -> from;
            case WEEK -> from.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY));
            case MONTH -> from.withDayOfMonth(1);
        };
        for (; !period.isAfter(to); period = next(period, granularity)) {
            starts.add(period);
        }
        List<LocalDate> edges = new ArrayList<>(starts);
        edges.add(period);
        String bounds = edges.stream().map(day -> "\"" + day.atStartOfDay(zone).toInstant() + "\"")
                .collect(Collectors.joining(",", "{", "}"));
        return new Periods(starts, bounds);
    }

    private static LocalDate next(LocalDate period, Granularity granularity) {
        return switch (granularity) {
            case DAY -> period.plusDays(1);
            case WEEK -> period.plusWeeks(1);
            case MONTH -> period.plusMonths(1);
        };
    }

    @Override
    public List<BucketCount> distribution(IndicatorQuery query, Dimension dimension, Instant now) {
        MapSqlParameterSource params = new MapSqlParameterSource("now", Timestamp.from(now));
        String where = cohort(query, "created_at", params) + " AND " + NOT_REMOVED;
        String sql = switch (dimension) {
            case LOCALITY -> "SELECT COALESCE(min(locality), '" + Dimension.UNKNOWN + "') AS bucket, count(*) AS total"
                    + " FROM report_fact WHERE " + where + " GROUP BY locality_key";
            case CLOSURE_REASON -> "SELECT COALESCE(closure_reason, '" + Dimension.UNKNOWN + "') AS bucket, count(*) AS total"
                    + " FROM report_fact WHERE " + where + " AND status = 'CLOSED' GROUP BY 1";
            default -> "SELECT " + bucket(dimension) + " AS bucket, count(*) AS total FROM report_fact WHERE "
                    + where + " GROUP BY 1";
        };
        return jdbc.query(sql, params, (rs, row) -> new BucketCount(rs.getString("bucket"), rs.getLong("total")));
    }

    private static String bucket(Dimension dimension) {
        return switch (dimension) {
            case TYPE -> "report_type";
            case SPECIES -> "species";
            case SEX -> unknownIfNull("sex");
            case SIZE -> unknownIfNull("size_category");
            case AGE -> unknownIfNull("age_category");
            case STATUS -> """
                    CASE WHEN status = 'CLOSED' THEN 'CLOSED'
                         WHEN valid_until IS NULL THEN 'VALIDITY_UNKNOWN'
                         WHEN valid_until > :now THEN 'ACTIVE'
                         ELSE 'EXPIRED_WITHOUT_CLOSURE' END""";
            case LOCALITY, CLOSURE_REASON -> throw new IllegalArgumentException(dimension.name());
        };
    }

    private static String unknownIfNull(String column) {
        return "COALESCE(" + column + ", '" + Dimension.UNKNOWN + "')";
    }

    @Override
    public ResolutionTime resolutionTime(IndicatorQuery query, int minimumSample) {
        MapSqlParameterSource params = new MapSqlParameterSource();
        String sql = """
                SELECT count(*) FILTER (WHERE closed_at IS NOT NULL) AS sample,
                       count(*) FILTER (WHERE closed_at IS NULL) AS without_time,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY hours) FILTER (WHERE closed_at IS NOT NULL) AS median,
                       percentile_cont(0.9) WITHIN GROUP (ORDER BY hours) FILTER (WHERE closed_at IS NOT NULL) AS p90
                  FROM (SELECT closed_at,
                               GREATEST(0, extract(epoch FROM closed_at - created_at) / 3600.0) AS hours
                          FROM report_fact
                         WHERE %s AND %s) resolved
                """.formatted(cohort(query, "created_at", params), DECLARED_RESOLUTION);
        return jdbc.queryForObject(sql, params, (rs, row) -> {
            long sample = rs.getLong("sample");
            boolean enough = sample >= minimumSample && sample > 0;
            return new ResolutionTime(sample, rs.getLong("without_time"),
                    enough ? round(rs.getDouble("median")) : null, enough ? round(rs.getDouble("p90")) : null,
                    minimumSample);
        });
    }

    @Override
    public List<TrendPoint> trend(IndicatorQuery query, Granularity granularity) {
        Periods periods = periods(query.from(), query.to(), granularity);
        MapSqlParameterSource createdParams = new MapSqlParameterSource("bounds", periods.bounds());
        String created = """
                SELECT width_bucket(created_at, CAST(:bounds AS timestamptz[])) AS period, count(*) AS total
                  FROM report_fact WHERE %s AND %s GROUP BY 1
                """.formatted(cohort(query, "created_at", createdParams), NOT_REMOVED);
        // Resolutions of the cohort only (never of reports outside it), placed by closure time;
        // closures after the window fall outside the axis.
        MapSqlParameterSource closedParams = new MapSqlParameterSource("bounds", periods.bounds());
        String resolved = """
                SELECT width_bucket(closed_at, CAST(:bounds AS timestamptz[])) AS period, count(*) AS total
                  FROM report_fact WHERE %s AND %s AND closed_at >= :rangeStart AND closed_at < :rangeEnd GROUP BY 1
                """.formatted(cohort(query, "created_at", closedParams), DECLARED_RESOLUTION);

        Map<LocalDate, long[]> counts = new HashMap<>();
        jdbc.query(created, createdParams, rs -> {
            counts.computeIfAbsent(periods.start(rs.getInt("period")), key -> new long[2])[0] = rs.getLong("total");
        });
        jdbc.query(resolved, closedParams, rs -> {
            counts.computeIfAbsent(periods.start(rs.getInt("period")), key -> new long[2])[1] = rs.getLong("total");
        });
        List<TrendPoint> points = new ArrayList<>();
        counts.forEach((period, values) -> points.add(new TrendPoint(period, values[0], values[1])));
        return points;
    }

    @Override
    public DataQuality dataQuality() {
        long[] levels = jdbc.queryForObject("""
                SELECT count(*) FILTER (WHERE data_level = 'FULL') AS full_data,
                       count(*) FILTER (WHERE data_level = 'MINIMAL') AS minimal_data,
                       count(*) FILTER (WHERE report_type IS NULL AND status IS NOT NULL) AS unclassified
                  FROM report_fact
                """, new MapSqlParameterSource(), (rs, row) -> new long[]{rs.getLong("full_data"),
                rs.getLong("minimal_data"), rs.getLong("unclassified")});
        return quality(levels);
    }

    /** Data quality from the report-level counts plus the coverage and quarantine tables. */
    private DataQuality quality(long[] levels) {
        MapSqlParameterSource none = new MapSqlParameterSource();
        List<PartitionCoverage> coverage = new ArrayList<>();
        Instant[] last = {null};
        jdbc.query("SELECT * FROM source_coverage ORDER BY topic, partition_no", none, rs -> {
            long first = rs.getLong("first_offset");
            coverage.add(new PartitionCoverage(rs.getString("topic"), rs.getInt("partition_no"), first,
                    rs.getLong("last_offset"), first == 0 && !rs.getBoolean("history_gap")));
            Instant updated = rs.getTimestamp("updated_at").toInstant();
            if (last[0] == null || updated.isAfter(last[0])) {
                last[0] = updated;
            }
        });
        Long open = jdbc.queryForObject("SELECT count(*) FROM quarantined_event WHERE status = 'OPEN'", none, Long.class);
        return new DataQuality(levels[0], levels[1], levels[2], open == null ? 0 : open, coverage, last[0], history.verified(coverage));
    }

    /** Selection by a time column within the query's dates, plus the category filters. */
    private String cohort(IndicatorQuery query, String timeColumn, MapSqlParameterSource params) {
        List<String> conditions = new ArrayList<>();
        conditions.add("report_type IS NOT NULL");
        conditions.add(timeColumn + " >= :rangeStart");
        conditions.add(timeColumn + " < :rangeEnd");
        params.addValue("rangeStart", Timestamp.from(query.from().atStartOfDay(zone).toInstant()));
        params.addValue("rangeEnd", Timestamp.from(query.to().plusDays(1).atStartOfDay(zone).toInstant()));
        String filters = filters(query, "", params);
        if (!filters.isEmpty()) {
            conditions.add(filters);
        }
        return String.join(" AND ", conditions);
    }

    /** The category filters of a query; parameter names get {@code suffix} so several can coexist. */
    private static String filters(IndicatorQuery query, String suffix, MapSqlParameterSource params) {
        List<String> conditions = new ArrayList<>();
        if (query.type() != null) {
            conditions.add("report_type = :type" + suffix);
            params.addValue("type" + suffix, query.type().name());
        }
        if (query.species() != null) {
            conditions.add("species = :species" + suffix);
            params.addValue("species" + suffix, query.species().name());
        }
        if (query.localityKey() != null) {
            conditions.add("locality_key = :locality" + suffix);
            params.addValue("locality" + suffix, query.localityKey());
        }
        return String.join(" AND ", conditions);
    }

    @Override
    public Map<LocalDate, long[]> monthlyCounts(List<IndicatorQuery> queries) {
        IndicatorQuery window = queries.get(0);
        MapSqlParameterSource params = new MapSqlParameterSource("zone", zone.getId())
                .addValue("rangeStart", Timestamp.from(window.from().atStartOfDay(zone).toInstant()))
                .addValue("rangeEnd", Timestamp.from(window.to().plusDays(1).atStartOfDay(zone).toInstant()));
        StringBuilder columns = new StringBuilder();
        for (int i = 0; i < queries.size(); i++) {
            String filters = filters(queries.get(i), "_" + i, params);
            columns.append(", count(*)").append(filters.isEmpty() ? "" : " FILTER (WHERE " + filters + ")")
                    .append(" AS q").append(i);
        }
        // Removed reports are included: a difference in removals must not isolate a report either.
        String sql = "SELECT date_trunc('month', created_at AT TIME ZONE :zone)::date AS month" + columns
                + " FROM report_fact WHERE report_type IS NOT NULL AND created_at >= :rangeStart"
                + " AND created_at < :rangeEnd GROUP BY 1";
        Map<LocalDate, long[]> months = new HashMap<>();
        jdbc.query(sql, params, rs -> {
            long[] counts = new long[queries.size()];
            for (int i = 0; i < counts.length; i++) {
                counts[i] = rs.getLong("q" + i);
            }
            months.put(rs.getObject("month", LocalDate.class), counts);
        });
        return months;
    }

    private static double round(double hours) {
        return Math.round(hours * 10.0) / 10.0;
    }
}
