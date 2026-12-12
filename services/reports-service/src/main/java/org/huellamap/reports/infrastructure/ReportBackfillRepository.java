package org.huellamap.reports.infrastructure;

import org.huellamap.reports.application.port.ReportBackfill;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.Optional;
import java.util.UUID;

@Repository
public class ReportBackfillRepository implements ReportBackfill {
    private final JdbcTemplate jdbc;
    private final ReportRepository reports;

    public ReportBackfillRepository(JdbcTemplate jdbc, ReportRepository reports) {
        this.jdbc = jdbc;
        this.reports = reports;
    }

    @Override
    @Transactional
    public Progress start(UUID id, Scope scope) {
        jdbc.update("""
                INSERT INTO report_backfill (id, report_id, created_from, created_before)
                VALUES (?, ?, ?, ?) ON CONFLICT (id) DO NOTHING
                """, id, scope.reportId(), timestamp(scope.createdFrom()), timestamp(scope.createdBefore()));
        Progress progress = get(id, false).orElseThrow();
        if (!progress.scope().equals(scope)) {
            throw new IllegalStateException("Backfill ID already belongs to a different scope.");
        }
        return progress;
    }

    @Override
    public Optional<Progress> get(UUID id) {
        return get(id, false);
    }

    @Override
    @Transactional
    public Optional<Progress> advance(UUID id, long batch, int limit) {
        return get(id, true).map(progress -> {
            if (batch > progress.nextBatch()) {
                throw new IllegalStateException("Backfill batches must be submitted in order.");
            }
            if (progress.complete() || batch < progress.nextBatch()) {
                return progress;
            }

            Scope scope = progress.scope();
            var candidates = jdbc.queryForList("""
                    SELECT id FROM reports
                     WHERE (CAST(? AS uuid) IS NULL OR id > ?)
                       AND (CAST(? AS uuid) IS NULL OR id = ?)
                       AND (CAST(? AS timestamptz) IS NULL OR created_at >= ?)
                       AND (CAST(? AS timestamptz) IS NULL OR created_at < ?)
                       AND created_at <= ?
                     ORDER BY id LIMIT ?
                    """, UUID.class, progress.cursor(), progress.cursor(), scope.reportId(), scope.reportId(),
                    timestamp(scope.createdFrom()), timestamp(scope.createdFrom()), timestamp(scope.createdBefore()),
                    timestamp(scope.createdBefore()), timestamp(progress.startedAt()), limit);
            UUID cursor = progress.cursor();
            long enqueued = 0;
            for (UUID reportId : candidates) {
                UUID eventId = UUID.nameUUIDFromBytes(("ReportSnapshot/" + id + "/" + reportId)
                        .getBytes(StandardCharsets.UTF_8));
                if (reports.enqueueSnapshot(reportId, eventId).isPresent()) {
                    enqueued++;
                }
                cursor = reportId;
            }
            jdbc.update("""
                    UPDATE report_backfill SET cursor_id = ?, next_batch = next_batch + 1,
                           enqueued_count = enqueued_count + ?, complete = ? WHERE id = ?
                    """, cursor, enqueued, candidates.size() < limit, id);
            return get(id, false).orElseThrow();
        });
    }

    private Optional<Progress> get(UUID id, boolean lock) {
        return jdbc.query("SELECT * FROM report_backfill WHERE id = ?" + (lock ? " FOR UPDATE" : ""),
                (rs, row) -> new Progress(id, new Scope(rs.getObject("report_id", UUID.class),
                        instant(rs.getTimestamp("created_from")), instant(rs.getTimestamp("created_before"))),
                        instant(rs.getTimestamp("started_at")), rs.getObject("cursor_id", UUID.class),
                        rs.getLong("next_batch"), rs.getLong("enqueued_count"), rs.getBoolean("complete")), id)
                .stream().findFirst();
    }

    private static Timestamp timestamp(Instant instant) {
        return instant == null ? null : Timestamp.from(instant);
    }

    private static Instant instant(Timestamp timestamp) {
        return timestamp == null ? null : timestamp.toInstant();
    }
}
