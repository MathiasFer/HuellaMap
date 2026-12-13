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
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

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
        String sql = """
                SELECT count(*) FILTER (WHERE %s) AS total,
                       count(*) FILTER (WHERE status = 'PUBLISHED' AND valid_until > :now) AS active,
                       count(*) FILTER (WHERE status = 'PUBLISHED' AND valid_until <= :now) AS expired,
                       count(*) FILTER (WHERE status = 'PUBLISHED' AND valid_until IS NULL) AS validity_unknown,
                       count(*) FILTER (WHERE status = 'CLOSED' AND closure_reason = 'REUNITED') AS reunited,
                       count(*) FILTER (WHERE status = 'CLOSED' AND closure_reason = 'ADOPTED') AS adopted,
                       count(*) FILTER (WHERE status = 'CLOSED' AND closure_reason = 'EXPIRED') AS expired_closure,
                       count(*) FILTER (WHERE status = 'CLOSED' AND closure_reason IS NULL) AS reason_unknown,
                       count(*) FILTER (WHERE status = 'REMOVED') AS removed
                  FROM report_fact
                 WHERE %s
                """.formatted(NOT_REMOVED, cohort(query, "created_at", params));
        return jdbc.queryForObject(sql, params, (rs, row) -> {
            Map<String, Long> closed = new LinkedHashMap<>();
            closed.put("REUNITED", rs.getLong("reunited"));
            closed.put("ADOPTED", rs.getLong("adopted"));
            closed.put("EXPIRED", rs.getLong("expired_closure"));
            closed.put(Dimension.UNKNOWN, rs.getLong("reason_unknown"));
            return new CohortCounts(rs.getLong("total"), rs.getLong("active"), rs.getLong("expired"),
                    rs.getLong("validity_unknown"), closed, rs.getLong("removed"));
        });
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
        MapSqlParameterSource createdParams = trendParams(granularity);
        String created = """
                SELECT date_trunc(:unit, created_at AT TIME ZONE :zone)::date AS period, count(*) AS total
                  FROM report_fact WHERE %s AND %s GROUP BY 1
                """.formatted(cohort(query, "created_at", createdParams), NOT_REMOVED);
        // Resolutions of the cohort only (never of reports outside it), placed by closure time;
        // closures after the window fall outside the axis.
        MapSqlParameterSource closedParams = trendParams(granularity);
        String resolved = """
                SELECT date_trunc(:unit, closed_at AT TIME ZONE :zone)::date AS period, count(*) AS total
                  FROM report_fact WHERE %s AND %s AND closed_at >= :rangeStart AND closed_at < :rangeEnd GROUP BY 1
                """.formatted(cohort(query, "created_at", closedParams), DECLARED_RESOLUTION);

        Map<LocalDate, long[]> periods = new HashMap<>();
        jdbc.query(created, createdParams, rs -> {
            periods.computeIfAbsent(rs.getObject("period", LocalDate.class), key -> new long[2])[0] = rs.getLong("total");
        });
        jdbc.query(resolved, closedParams, rs -> {
            periods.computeIfAbsent(rs.getObject("period", LocalDate.class), key -> new long[2])[1] = rs.getLong("total");
        });
        List<TrendPoint> points = new ArrayList<>();
        periods.forEach((period, values) -> points.add(new TrendPoint(period, values[0], values[1])));
        return points;
    }

    private MapSqlParameterSource trendParams(Granularity granularity) {
        return new MapSqlParameterSource("unit", granularity.name().toLowerCase())
                .addValue("zone", zone.getId());
    }

    @Override
    public DataQuality dataQuality() {
        MapSqlParameterSource none = new MapSqlParameterSource();
        long[] levels = jdbc.queryForObject("""
                SELECT count(*) FILTER (WHERE data_level = 'FULL') AS full_data,
                       count(*) FILTER (WHERE data_level = 'MINIMAL') AS minimal_data,
                       count(*) FILTER (WHERE report_type IS NULL AND status IS NOT NULL) AS unclassified
                  FROM report_fact
                """, none, (rs, row) -> new long[]{rs.getLong("full_data"), rs.getLong("minimal_data"),
                rs.getLong("unclassified")});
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
