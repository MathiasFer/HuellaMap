package org.huellamap.search.adapter.out.persistence;

import org.huellamap.search.application.SourcePosition;
import org.huellamap.search.application.IndexOperation;
import org.huellamap.search.application.port.out.DeadLetterStore;
import org.springframework.jdbc.core.JdbcTemplate;

/**
 * Stores quarantined events without their body. A redelivery of the same record for the same
 * reason only increments its occurrence counter.
 */
public class JdbcDeadLetterStore implements DeadLetterStore {
    private final JdbcTemplate jdbc;

    public JdbcDeadLetterStore(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public void store(DeadLetter letter) {
        SourcePosition position = letter.position();
        jdbc.update("""
                INSERT INTO dead_letter_event
                    (topic, partition_no, record_offset, event_id, report_id, reason_code, detail,
                     payload_bytes, payload_sha256)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (topic, partition_no, record_offset, reason_code) DO UPDATE
                   SET occurrences = dead_letter_event.occurrences + 1,
                       last_seen_at = now(),
                       detail = EXCLUDED.detail
                """,
                position == null ? null : position.topic(),
                position == null ? null : position.partition(),
                position == null ? null : position.offset(),
                truncate(letter.eventId(), 64), letter.reportId(), truncate(letter.reasonCode(), 40),
                truncate(letter.detail(), 500), letter.payloadBytes(), letter.payloadSha256());
    }

    @Override
    public void resolveIndexFailure(IndexOperation operation) {
        jdbc.update("""
                UPDATE dead_letter_event SET resolved_at = now()
                 WHERE reason_code = 'INDEX_REJECTED' AND event_id = ? AND report_id = ?
                   AND detail = ? AND resolved_at IS NULL
                """, operation.eventId().toString(), operation.reportId(), operation.target().indexName());
    }

    private static String truncate(String value, int max) {
        return value == null || value.length() <= max ? value : value.substring(0, max);
    }
}
