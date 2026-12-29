package org.huellamap.map.adapter.out.persistence;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.map.application.MapReader;
import org.huellamap.map.domain.BoundingBox;
import org.huellamap.map.domain.DensityPolicy.CellCount;
import org.huellamap.map.domain.GridArea;
import org.huellamap.map.domain.MapFilters;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.List;

public class JdbcMapReader implements MapReader {
    /** Widens the index lookup slightly; the exact cell test decides, so no border point is lost. */
    private static final double MARGIN_DEGREES = 1e-6;
    private static final String VISIBLE = """
            WITH located AS (
                SELECT report_id, type, species, locality, published_at, ST_X(location) AS lon, ST_Y(location) AS lat,
                       floor((ST_X(ST_Transform(location, 3857)) + :half) / :cell)::bigint AS col,
                       floor((ST_Y(ST_Transform(location, 3857)) + :half) / :cell)::bigint AS cell_row
                  FROM map_report
                 WHERE NOT removed AND valid_until > :now
                   AND location && ST_MakeEnvelope(:west, :south, :east, :north, 4326)%s
            ), visible AS (
                SELECT * FROM located
                 WHERE col BETWEEN :minCol AND :maxCol AND cell_row BETWEEN :minRow AND :maxRow
            )
            """;
    // The array slice needs an escaped colon: otherwise it reads as a named parameter.
    private static final String GROUPS = """
            SELECT count(*) AS total, avg(lon) AS lon, avg(lat) AS lat,
                   min(lon) AS west, max(lon) AS east, min(lat) AS south, max(lat) AS north,
                   CASE WHEN min(lon) = max(lon) AND min(lat) = max(lat) THEN
                       to_jsonb((array_agg(jsonb_build_object('id', report_id, 'type', type, 'species', species,
                                                              'locality', locality, 'publishedAt', published_at)
                                           ORDER BY published_at DESC, report_id))[1\\:%d])
                   END AS reports
              FROM visible GROUP BY col, cell_row ORDER BY col, cell_row
            """.formatted(STACK_LIMIT);
    private static final String DENSITY = """
            SELECT col, cell_row, count(*) AS total, mode() WITHIN GROUP (ORDER BY locality) AS locality
              FROM visible GROUP BY col, cell_row ORDER BY col, cell_row
            """;
    private static final TypeReference<List<Pin>> PINS = new TypeReference<>() { };

    private final NamedParameterJdbcTemplate jdbc;
    private final ObjectMapper json;
    private final ZoneId zone;

    public JdbcMapReader(NamedParameterJdbcTemplate jdbc, ObjectMapper json, ZoneId zone) {
        this.jdbc = jdbc;
        this.json = json;
        this.zone = zone;
    }

    @Override
    public List<Group> groups(GridArea area, MapFilters filters, Instant now) {
        MapSqlParameterSource parameters = parameters(area, now);
        return jdbc.query(VISIBLE.formatted(conditions(filters, parameters)) + GROUPS, parameters, (rs, row) -> {
            List<Pin> reports = pins(rs);
            BoundingBox bounds = reports.isEmpty() ? extent(rs) : null;
            return new Group(rs.getDouble("lat"), rs.getDouble("lon"), rs.getLong("total"), bounds, reports);
        });
    }

    @Override
    public List<CellCount> density(GridArea area, MapFilters filters, Instant now) {
        MapSqlParameterSource parameters = parameters(area, now);
        return jdbc.query(VISIBLE.formatted(conditions(filters, parameters)) + DENSITY, parameters, (rs, row) ->
                new CellCount(rs.getLong("col"), rs.getLong("cell_row"), rs.getLong("total"), rs.getString("locality")));
    }

    private static MapSqlParameterSource parameters(GridArea area, Instant now) {
        BoundingBox bounds = area.bounds();
        double cell = area.projectedCellMeters();
        return new MapSqlParameterSource()
                .addValue("now", Timestamp.from(now))
                .addValue("cell", cell)
                .addValue("half", cell * (1L << area.level()) / 2)
                .addValue("west", bounds.west() - MARGIN_DEGREES).addValue("east", bounds.east() + MARGIN_DEGREES)
                .addValue("south", bounds.south() - MARGIN_DEGREES).addValue("north", bounds.north() + MARGIN_DEGREES)
                .addValue("minCol", area.minColumn()).addValue("maxCol", area.maxColumn())
                .addValue("minRow", area.minRow()).addValue("maxRow", area.maxRow());
    }

    private String conditions(MapFilters filters, MapSqlParameterSource parameters) {
        StringBuilder sql = new StringBuilder();
        if (!filters.types().isEmpty()) {
            sql.append(" AND type IN (:types)");
            parameters.addValue("types", filters.types().stream().map(Enum::name).toList());
        }
        if (!filters.species().isEmpty()) {
            sql.append(" AND species IN (:species)");
            parameters.addValue("species", filters.species().stream().map(Enum::name).toList());
        }
        if (filters.publishedFrom() != null) {
            sql.append(" AND published_at >= :from");
            parameters.addValue("from", startOf(filters.publishedFrom()));
        }
        if (filters.publishedTo() != null) {
            sql.append(" AND published_at < :until");
            parameters.addValue("until", startOf(filters.publishedTo().plusDays(1)));
        }
        if (!filters.sources().isEmpty()) {
            sql.append(" AND source IN (:sources)");
            parameters.addValue("sources", filters.sources());
        }
        return sql.toString();
    }

    private Timestamp startOf(LocalDate day) {
        return Timestamp.from(day.atStartOfDay(zone).toInstant());
    }

    private static BoundingBox extent(ResultSet rs) throws SQLException {
        // Reports that differ in one axis only would give an empty rectangle.
        double margin = 0.0005;
        return new BoundingBox(Math.max(-180, rs.getDouble("west") - margin), Math.max(-90, rs.getDouble("south") - margin),
                Math.min(180, rs.getDouble("east") + margin), Math.min(90, rs.getDouble("north") + margin));
    }

    private List<Pin> pins(ResultSet rs) throws SQLException {
        String value = rs.getString("reports");
        if (value == null) {
            return List.of();
        }
        try {
            return json.readValue(value, PINS);
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException("The database returned an unreadable group.");
        }
    }
}
