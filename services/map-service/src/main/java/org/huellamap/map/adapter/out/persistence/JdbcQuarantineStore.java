package org.huellamap.map.adapter.out.persistence;

import org.huellamap.map.application.QuarantineStore;
import org.huellamap.map.application.RecordFingerprint;
import org.huellamap.map.application.SourcePosition;
import org.springframework.jdbc.core.JdbcTemplate;

import java.time.Duration;
import java.util.UUID;

public class JdbcQuarantineStore implements QuarantineStore {
    private final JdbcTemplate jdbc;

    public JdbcQuarantineStore(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public void store(SourcePosition position, UUID eventId, UUID reportId, String reasonCode, String detail,
                      RecordFingerprint fingerprint) {
        jdbc.update("""
                INSERT INTO quarantined_event (topic, partition_no, record_offset, event_id, report_id, reason_code,
                                               detail, payload_bytes, payload_sha256)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (topic, partition_no, record_offset) DO NOTHING
                """, position.topic(), position.partition(), position.offset(), eventId, reportId, reasonCode, detail,
                fingerprint.bytes(), fingerprint.sha256());
    }

    @Override
    public long count() {
        Long count = jdbc.queryForObject("SELECT count(*) FROM quarantined_event", Long.class);
        return count == null ? 0 : count;
    }

    @Override
    public int removeOlderThan(Duration age) {
        return jdbc.update("DELETE FROM quarantined_event WHERE seen_at < now() - (? * interval '1 second')",
                age.toSeconds());
    }
}
