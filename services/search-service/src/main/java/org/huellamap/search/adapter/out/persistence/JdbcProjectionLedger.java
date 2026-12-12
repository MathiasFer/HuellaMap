package org.huellamap.search.adapter.out.persistence;

import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.port.out.ProjectionLedger;
import org.huellamap.search.domain.ProcessingOutcome;
import org.huellamap.search.domain.ProjectionState;
import org.huellamap.search.domain.ReportEvent;
import org.springframework.jdbc.core.JdbcTemplate;

import java.util.UUID;

/** PostgreSQL inbox and version ledger. Every method expects an active transaction. */
public class JdbcProjectionLedger implements ProjectionLedger {
    private final JdbcTemplate jdbc;

    public JdbcProjectionLedger(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public ProjectionState lock(ProjectionTarget target, UUID reportId) {
        jdbc.update("""
                INSERT INTO projection_state (projection, report_id) VALUES (?, ?)
                ON CONFLICT (projection, report_id) DO NOTHING
                """, target.indexName(), reportId);
        return jdbc.queryForObject("""
                SELECT last_version, removed, unordered_removal, fingerprint FROM projection_state
                 WHERE projection = ? AND report_id = ?
                   FOR UPDATE
                """, (rs, row) -> new ProjectionState(reportId, rs.getObject("last_version", Long.class),
                        rs.getBoolean("removed"), rs.getBoolean("unordered_removal"), rs.getString("fingerprint")),
                target.indexName(), reportId);
    }

    @Override
    public boolean isProcessed(ProjectionTarget target, UUID eventId) {
        Boolean exists = jdbc.queryForObject(
                "SELECT EXISTS (SELECT 1 FROM processed_event WHERE projection = ? AND event_id = ?)",
                Boolean.class, target.indexName(), eventId);
        return Boolean.TRUE.equals(exists);
    }

    @Override
    public void record(ProjectionTarget target, ReportEvent event, ProjectionState state, ProcessingOutcome outcome) {
        if (outcome == ProcessingOutcome.DUPLICATE) {
            return;
        }
        jdbc.update("""
                UPDATE projection_state
                   SET last_version = ?, removed = ?, unordered_removal = ?, fingerprint = ?,
                       last_event_id = ?, updated_at = now()
                 WHERE projection = ? AND report_id = ?
                """, state.lastVersion(), state.removed(), state.unorderedRemoval(), state.fingerprint(),
                event.eventId(), target.indexName(), state.reportId());
        jdbc.update("""
                INSERT INTO processed_event (projection, event_id, report_id, event_type, aggregate_version, outcome)
                VALUES (?, ?, ?, ?, ?, ?)
                """, target.indexName(), event.eventId(), event.reportId(), truncate(event.eventType()),
                event.aggregateVersion(), outcome.name());
    }

    private static String truncate(String value) {
        return value.length() <= 80 ? value : value.substring(0, 80);
    }
}
