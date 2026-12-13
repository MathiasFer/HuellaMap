package org.huellamap.analytics.adapter.out.persistence;

import org.huellamap.analytics.application.SourcePosition;
import org.huellamap.analytics.application.port.out.ProcessedEvents;
import org.huellamap.analytics.domain.ProcessingOutcome;
import org.huellamap.analytics.domain.ReportEvent;
import org.springframework.jdbc.core.JdbcTemplate;

import java.util.Optional;
import java.util.UUID;

public class JdbcProcessedEvents implements ProcessedEvents {
    private final JdbcTemplate jdbc;

    public JdbcProcessedEvents(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public Optional<ProcessingOutcome> find(UUID eventId) {
        return jdbc.query("SELECT outcome FROM processed_event WHERE event_id = ?",
                (rs, row) -> ProcessingOutcome.valueOf(rs.getString("outcome")), eventId).stream().findFirst();
    }

    @Override
    public boolean record(ReportEvent event, SourcePosition position, ProcessingOutcome outcome) {
        return jdbc.update("""
                INSERT INTO processed_event (event_id, report_id, event_type, schema_version, aggregate_version,
                                             outcome, topic, partition_no, record_offset)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (event_id) DO NOTHING
                """, event.eventId(), event.reportId(), event.eventType(), event.schemaVersion(),
                event.aggregateVersion(), outcome.name(), position.topic(), position.partition(),
                position.offset()) == 1;
    }

    @Override
    public void forget(UUID eventId) {
        jdbc.update("DELETE FROM processed_event WHERE event_id = ?", eventId);
    }
}
