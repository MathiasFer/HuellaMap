package org.huellamap.analytics.adapter.out.persistence;

import org.flywaydb.core.Flyway;
import org.huellamap.analytics.adapter.in.kafka.KafkaHistoryBoundary;
import org.huellamap.analytics.application.port.out.IndicatorReader;
import org.huellamap.analytics.domain.ReportType;
import org.huellamap.analytics.domain.Species;
import org.huellamap.analytics.domain.indicator.Granularity;
import org.huellamap.analytics.domain.indicator.IndicatorQuery;
import org.huellamap.analytics.domain.indicator.Indicators.TrendPoint;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

import java.sql.Timestamp;
import java.time.Instant;
import java.time.LocalDate;
import java.time.YearMonth;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Random;
import java.util.TreeMap;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * The single-scan {@link JdbcIndicatorReader#snapshot} and the boundary-bucketed trend must return
 * exactly what the per-figure queries and the previous {@code date_trunc(... AT TIME ZONE ...)}
 * trend return, on data that hits period edges, daylight-saving changes, removed, unclassified and
 * out-of-window reports. These figures feed the k-anonymity and anti-differencing decisions.
 */
class IndicatorQueryEquivalenceIT {
    private static final PostgreSQLContainer<?> POSTGRES =
            new PostgreSQLContainer<>(DockerImageName.parse("postgres:16-alpine"));
    private static final List<ZoneId> ZONES = List.of(ZoneId.of("America/Guayaquil"), ZoneId.of("America/New_York"),
            ZoneId.of("America/Santiago"));
    private static final Instant NOW = Instant.parse("2026-12-13T17:00:00Z");
    private static NamedParameterJdbcTemplate jdbc;

    @BeforeAll
    static void seed() {
        POSTGRES.start();
        DriverManagerDataSource dataSource = new DriverManagerDataSource(POSTGRES.getJdbcUrl(), POSTGRES.getUsername(),
                POSTGRES.getPassword());
        Flyway.configure().dataSource(dataSource).load().migrate();
        jdbc = new NamedParameterJdbcTemplate(dataSource);
        Random random = new Random(20261213L);
        List<MapSqlParameterSource> rows = new ArrayList<>();
        ZonedDateTime first = ZonedDateTime.of(2025, 11, 1, 0, 0, 0, 0, ZoneId.of("UTC"));
        for (int i = 0; i < 3000; i++) {
            ZoneId edgeZone = ZONES.get(random.nextInt(ZONES.size()));
            // A third of the reports sit within a minute of a local midnight, where periods meet.
            Instant created = i % 3 == 0
                    ? LocalDate.of(2025, 12, 1).plusDays(random.nextInt(450)).atStartOfDay(edgeZone).toInstant()
                            .plusSeconds(random.nextInt(121) - 60)
                    : first.toInstant().plusSeconds(random.nextLong(500L * 86400));
            boolean classified = random.nextInt(25) != 0;
            String status = switch (random.nextInt(10)) {
                case 0, 1, 2 -> "CLOSED";
                case 3 -> "REMOVED";
                default -> classified && random.nextInt(30) == 0 ? null : "PUBLISHED";
            };
            String reason = "CLOSED".equals(status) ? pick(random, "REUNITED", "ADOPTED", "EXPIRED", null)
                    : "REMOVED".equals(status) ? pick(random, "REMOVED", null) : null;
            Instant closed = status == null || "PUBLISHED".equals(status) || random.nextInt(8) == 0 ? null
                    : created.plusSeconds(random.nextLong(120L * 86400));
            String locality = pick(random, "Conocoto", "Cumbayá", "La Mariscal", "Tumbaco", null);
            rows.add(new MapSqlParameterSource("id", UUID.randomUUID())
                    .addValue("type", classified ? pick(random, "LOST", "FOUND", "SIGHTED", "ADOPTION") : null)
                    .addValue("species", classified ? pick(random, "DOG", "CAT", "OTHER") : null)
                    .addValue("locality", classified ? locality : null)
                    .addValue("localityKey", classified && locality != null ? locality.toLowerCase().replace('á', 'a') : null)
                    .addValue("created", classified ? Timestamp.from(created) : null)
                    .addValue("validUntil", random.nextInt(6) == 0 ? null : Timestamp.from(NOW.plusSeconds(random.nextLong(-90L, 90L) * 86400)))
                    .addValue("level", classified ? pick(random, "FULL", "MINIMAL") : null)
                    .addValue("status", status == null && !classified ? "PUBLISHED" : status)
                    .addValue("reason", reason)
                    .addValue("closed", closed == null ? null : Timestamp.from(closed)));
        }
        jdbc.batchUpdate("""
                INSERT INTO report_fact (report_id, report_type, species, locality, locality_key, created_at, valid_until,
                                         data_level, status, closure_reason, closed_at)
                VALUES (:id, :type, :species, :locality, :localityKey, :created, :validUntil, :level, :status, :reason, :closed)
                """, rows.toArray(MapSqlParameterSource[]::new));
    }

    @AfterAll
    static void stop() {
        POSTGRES.stop();
    }

    @Test
    void snapshotEqualsThePerFigureQueries() {
        for (ZoneId zone : ZONES) {
            JdbcIndicatorReader reader = new JdbcIndicatorReader(jdbc, zone, new KafkaHistoryBoundary(null, "reports.events"));
            for (IndicatorQuery query : queries()) {
                IndicatorReader.Snapshot actual = reader.snapshot(query, query.withBroaderFilters(), NOW);
                assertThat(actual.quality()).as("%s %s", zone, query).isEqualTo(reader.dataQuality());
                assertThat(actual.counts()).as("%s %s", zone, query).isEqualTo(reader.counts(query, NOW));
                assertThat(comparable(actual.monthlyCounts())).as("%s %s", zone, query)
                        .isEqualTo(comparable(reader.monthlyCounts(query.withBroaderFilters())));
            }
        }
    }

    @Test
    void trendEqualsTheTimeZoneTruncation() {
        int withData = 0;
        int compared = 0;
        for (ZoneId zone : ZONES) {
            JdbcIndicatorReader reader = new JdbcIndicatorReader(jdbc, zone, new KafkaHistoryBoundary(null, "reports.events"));
            for (IndicatorQuery query : queries()) {
                for (Granularity granularity : Granularity.values()) {
                    if (granularity == Granularity.DAY && query.days() > 92) {
                        continue;
                    }
                    Map<LocalDate, List<Long>> expected = previousTrend(query, granularity, zone);
                    assertThat(points(reader.trend(query, granularity)))
                            .as("%s %s %s", zone, granularity, query)
                            .isEqualTo(expected);
                    compared++;
                    withData += expected.isEmpty() ? 0 : 1;
                }
            }
        }
        assertThat(withData).as("comparisons with data").isGreaterThan(compared * 9 / 10);
    }

    private static List<IndicatorQuery> queries() {
        List<IndicatorQuery> queries = new ArrayList<>();
        List<YearMonth[]> windows = List.of(
                new YearMonth[]{YearMonth.of(2026, 1), YearMonth.of(2026, 12)},
                new YearMonth[]{YearMonth.of(2025, 12), YearMonth.of(2026, 3)},
                new YearMonth[]{YearMonth.of(2026, 3), YearMonth.of(2026, 3)},
                new YearMonth[]{YearMonth.of(2026, 11), YearMonth.of(2027, 1)},
                new YearMonth[]{YearMonth.of(2025, 11), YearMonth.of(2027, 2)});
        for (YearMonth[] window : windows) {
            queries.add(IndicatorQuery.months(window[0], window[1], null, null, null));
            queries.add(IndicatorQuery.months(window[0], window[1], ReportType.LOST, Species.DOG, null));
            queries.add(IndicatorQuery.months(window[0], window[1], null, Species.CAT, "Cumbayá"));
            queries.add(IndicatorQuery.months(window[0], window[1], ReportType.FOUND, null, "Conocoto"));
            queries.add(IndicatorQuery.months(window[0], window[1], ReportType.SIGHTED, Species.OTHER, "La Mariscal"));
        }
        return queries;
    }

    /** The trend SQL before this change, as the reference. */
    private static Map<LocalDate, List<Long>> previousTrend(IndicatorQuery query, Granularity granularity, ZoneId zone) {
        MapSqlParameterSource params = new MapSqlParameterSource("unit", granularity.name().toLowerCase())
                .addValue("zone", zone.getId())
                .addValue("rangeStart", Timestamp.from(query.from().atStartOfDay(zone).toInstant()))
                .addValue("rangeEnd", Timestamp.from(query.to().plusDays(1).atStartOfDay(zone).toInstant()))
                .addValue("type", query.type() == null ? null : query.type().name())
                .addValue("species", query.species() == null ? null : query.species().name())
                .addValue("locality", query.localityKey());
        String cohort = "report_type IS NOT NULL AND created_at >= :rangeStart AND created_at < :rangeEnd"
                + (query.type() == null ? "" : " AND report_type = :type")
                + (query.species() == null ? "" : " AND species = :species")
                + (query.localityKey() == null ? "" : " AND locality_key = :locality");
        Map<LocalDate, List<Long>> points = new TreeMap<>();
        jdbc.query("SELECT date_trunc(:unit, created_at AT TIME ZONE :zone)::date AS period, count(*) AS total"
                + " FROM report_fact WHERE " + cohort + " AND status IS DISTINCT FROM 'REMOVED' GROUP BY 1", params, rs -> {
            points.computeIfAbsent(rs.getObject("period", LocalDate.class), key -> new ArrayList<>(List.of(0L, 0L)))
                    .set(0, rs.getLong("total"));
        });
        jdbc.query("SELECT date_trunc(:unit, closed_at AT TIME ZONE :zone)::date AS period, count(*) AS total"
                + " FROM report_fact WHERE " + cohort + " AND status = 'CLOSED' AND closure_reason IN ('REUNITED', 'ADOPTED')"
                + " AND closed_at >= :rangeStart AND closed_at < :rangeEnd GROUP BY 1", params, rs -> {
            points.computeIfAbsent(rs.getObject("period", LocalDate.class), key -> new ArrayList<>(List.of(0L, 0L)))
                    .set(1, rs.getLong("total"));
        });
        return points;
    }

    private static Map<LocalDate, List<Long>> points(List<TrendPoint> trend) {
        Map<LocalDate, List<Long>> points = new TreeMap<>();
        trend.forEach(point -> points.put(point.periodStart(), List.of(point.created(), point.declaredResolutions())));
        return points;
    }

    private static Map<LocalDate, List<Long>> comparable(Map<LocalDate, long[]> months) {
        Map<LocalDate, List<Long>> result = new TreeMap<>();
        months.forEach((month, counts) -> result.put(month, Arrays.stream(counts).boxed().toList()));
        return result;
    }

    @SafeVarargs
    private static <T> T pick(Random random, T... values) {
        return values[random.nextInt(values.length)];
    }
}
