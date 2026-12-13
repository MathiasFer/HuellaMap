package org.huellamap.analytics.adapter.out.persistence;

import org.huellamap.analytics.application.QuarantinedEvent;
import org.huellamap.analytics.application.SourcePosition;
import org.huellamap.analytics.application.port.out.QuarantineStore;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

import java.sql.Timestamp;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

public class JdbcQuarantineStore implements QuarantineStore {
    private static final RowMapper<QuarantinedEvent> MAPPER = (rs, row) -> {
        Timestamp resolved = rs.getTimestamp("resolved_at");
        int bytes = rs.getInt("payload_bytes");
        Integer payloadBytes = rs.wasNull() ? null : bytes;
        long version = rs.getLong("aggregate_version");
        Long aggregateVersion = rs.wasNull() ? null : version;
        return new QuarantinedEvent(
                rs.getLong("id"),
                new SourcePosition(rs.getString("topic"), rs.getInt("partition_no"), rs.getLong("record_offset")),
                rs.getObject("event_id", UUID.class),
                rs.getObject("report_id", UUID.class),
                aggregateVersion,
                rs.getString("reason_code"),
                rs.getString("detail"),
                payloadBytes,
                rs.getString("payload_sha256"),
                QuarantinedEvent.Status.valueOf(rs.getString("status")),
                rs.getInt("attempts"),
                rs.getString("last_attempt"),
                rs.getString("resolution"),
                rs.getTimestamp("first_seen_at").toInstant(),
                resolved == null ? null : resolved.toInstant());
    };

    private final JdbcTemplate jdbc;

    public JdbcQuarantineStore(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public void store(QuarantinedEvent event) {
        SourcePosition position = event.position();
        jdbc.update("""
                INSERT INTO quarantined_event (topic, partition_no, record_offset, event_id, report_id,
                                               aggregate_version, reason_code, detail, payload_bytes, payload_sha256)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (topic, partition_no, record_offset, reason_code) DO NOTHING
                """, position.topic(), position.partition(), position.offset(), event.eventId(), event.reportId(),
                event.aggregateVersion(), truncate(event.reasonCode(), 64), truncate(event.detail(), 500), event.payloadBytes(),
                event.payloadSha256());
    }

    @Override
    public Optional<QuarantinedEvent> find(long id) {
        return jdbc.query("SELECT * FROM quarantined_event WHERE id = ?", MAPPER, id).stream().findFirst();
    }

    @Override
    public List<QuarantinedEvent> list(QuarantinedEvent.Status status, int limit) {
        return jdbc.query("SELECT * FROM quarantined_event WHERE status = ? ORDER BY first_seen_at, id LIMIT ?",
                MAPPER, status.name(), limit);
    }

    @Override
    public long countOpen() {
        Long count = jdbc.queryForObject("SELECT count(*) FROM quarantined_event WHERE status = 'OPEN'", Long.class);
        return count == null ? 0 : count;
    }

    @Override
    public void recordAttempt(long id, String outcome) {
        jdbc.update("UPDATE quarantined_event SET attempts = attempts + 1, last_attempt = ? WHERE id = ?",
                truncate(outcome, 64), id);
    }

    @Override
    public void resolve(long id, QuarantinedEvent.Status status, String resolution) {
        jdbc.update("""
                UPDATE quarantined_event
                   SET status = ?, resolution = ?, resolved_at = now(), attempts = attempts + 1, last_attempt = ?
                 WHERE id = ? AND status = 'OPEN'
                """, status.name(), truncate(resolution, 500), status.name(), id);
    }

    private static String truncate(String value, int max) {
        return value == null || value.length() <= max ? value : value.substring(0, max);
    }
}
