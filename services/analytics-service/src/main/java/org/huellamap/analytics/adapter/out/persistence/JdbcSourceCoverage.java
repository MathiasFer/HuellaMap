package org.huellamap.analytics.adapter.out.persistence;

import org.huellamap.analytics.application.SourcePosition;
import org.huellamap.analytics.application.port.out.SourceCoverage;
import org.springframework.jdbc.core.JdbcTemplate;

public class JdbcSourceCoverage implements SourceCoverage {
    private final JdbcTemplate jdbc;

    public JdbcSourceCoverage(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public void advance(SourcePosition position) {
        jdbc.update("""
                INSERT INTO source_coverage (topic, partition_no, first_offset, last_offset, history_gap)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (topic, partition_no) DO UPDATE
                   SET first_offset = LEAST(source_coverage.first_offset, EXCLUDED.first_offset),
                       last_offset = GREATEST(source_coverage.last_offset, EXCLUDED.last_offset),
                       history_gap = source_coverage.history_gap
                           OR EXCLUDED.last_offset > source_coverage.last_offset + 1,
                       updated_at = now()
                """, position.topic(), position.partition(), position.offset(), position.offset(), position.offset() != 0);
    }
}
