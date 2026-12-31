package org.huellamap.map.adapter.out.persistence;

import org.huellamap.map.application.ReportStore;
import org.huellamap.map.domain.GeoPoint;
import org.huellamap.map.domain.MapReport;
import org.huellamap.map.domain.ProjectionState;
import org.springframework.jdbc.core.JdbcTemplate;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.UUID;

public class JdbcReportStore implements ReportStore {
    private static final String ERASE = """
            type = NULL, species = NULL, locality = NULL, published_at = NULL, valid_until = NULL,
            location = NULL, source = NULL""";
    private final JdbcTemplate jdbc;

    public JdbcReportStore(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public ProjectionState lock(UUID reportId) {
        // The insert makes concurrent first events of one report wait for each other.
        jdbc.update("INSERT INTO map_report (report_id, removed) VALUES (?, true) ON CONFLICT DO NOTHING", reportId);
        return jdbc.queryForObject("""
                SELECT version, removed, unordered_removal FROM map_report WHERE report_id = ? FOR UPDATE
                """, (rs, row) -> {
            Long version = rs.getObject("version", Long.class);
            boolean unordered = rs.getBoolean("unordered_removal");
            return version == null && !unordered ? ProjectionState.UNKNOWN
                    : new ProjectionState(version, rs.getBoolean("removed"), unordered);
        }, reportId);
    }

    @Override
    public void save(UUID reportId, ProjectionState state, MapReport report) {
        if (report == null) {
            jdbc.update("UPDATE map_report SET version = ?, removed = true, unordered_removal = ?, updated_at = now(), "
                    + ERASE + " WHERE report_id = ?", state.version(), state.unorderedRemoval(), reportId);
            return;
        }
        GeoPoint point = report.point();
        jdbc.update("""
                UPDATE map_report
                   SET version = ?, removed = false, unordered_removal = false, updated_at = now(),
                       type = ?, species = ?, locality = ?, published_at = ?, valid_until = ?,
                       location = ST_SetSRID(ST_MakePoint(?::float8, ?::float8), 4326)
                 WHERE report_id = ?
                """, state.version(), report.type().name(), report.species().name(), report.locality(),
                Timestamp.from(report.publishedAt()), Timestamp.from(report.validUntil()),
                point == null ? null : point.longitude(), point == null ? null : point.latitude(), reportId);
    }

    @Override
    public int removeExpired(Instant now) {
        return jdbc.update("UPDATE map_report SET removed = true, updated_at = now(), " + ERASE
                + " WHERE NOT removed AND valid_until <= ?", Timestamp.from(now));
    }
}
