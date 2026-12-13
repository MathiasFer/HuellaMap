package org.huellamap.search.adapter.out.persistence;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.search.application.IndexOperation;
import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.port.out.PendingIndexOperations;
import org.huellamap.search.domain.ReportDocument;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.List;
import java.util.UUID;
import java.util.function.Predicate;

/** PostgreSQL queue of index operations, one row per report and generation. */
public class JdbcPendingIndexOperations implements PendingIndexOperations {
    private final JdbcTemplate jdbc;
    private final ObjectMapper objectMapper;
    private final TransactionTemplate ownTransaction;

    public JdbcPendingIndexOperations(JdbcTemplate jdbc, ObjectMapper objectMapper,
                                      PlatformTransactionManager transactions) {
        this.jdbc = jdbc;
        this.objectMapper = objectMapper;
        this.ownTransaction = new TransactionTemplate(transactions);
        this.ownTransaction.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
    }

    @Override
    public void enqueue(IndexOperation operation) {
        jdbc.update("""
                INSERT INTO index_operation (projection, report_id, event_id, version, document)
                VALUES (?, ?, ?, ?, ?::jsonb)
                ON CONFLICT (projection, report_id) DO UPDATE
                   SET event_id = EXCLUDED.event_id, version = EXCLUDED.version, document = EXCLUDED.document,
                       enqueued_at = now(), attempts = 0, last_error = NULL, rejected = false
                """, operation.target().indexName(), operation.reportId(), operation.eventId(),
                operation.version(), write(operation.document()));
    }

    @Override
    public boolean process(ProjectionTarget target, UUID reportId, Predicate<IndexOperation> apply) {
        return process(target, reportId, null, apply);
    }

    @Override
    public boolean processRejected(ProjectionTarget target, UUID reportId, long version,
                                   Predicate<IndexOperation> apply) {
        return process(target, reportId, version, apply);
    }

    private boolean process(ProjectionTarget target, UUID reportId, Long rejectedVersion,
                            Predicate<IndexOperation> apply) {
        try {
            return Boolean.TRUE.equals(ownTransaction.execute(status -> {
                List<IndexOperation> found = jdbc.query("""
                        SELECT event_id, version, document::text AS document FROM index_operation
                         WHERE projection = ? AND report_id = ?
                           AND ((CAST(? AS bigint) IS NULL AND NOT rejected) OR (rejected AND version = ?))
                           FOR UPDATE SKIP LOCKED
                        """, (rs, row) -> new IndexOperation(target, reportId, rs.getLong("version"),
                                read(rs.getString("document")), rs.getObject("event_id", UUID.class)),
                        target.indexName(), reportId, rejectedVersion, rejectedVersion);
                if (found.isEmpty()) {
                    return false;
                }
                IndexOperation operation = found.get(0);
                if (!apply.test(operation)) {
                    jdbc.update("UPDATE index_operation SET rejected = true WHERE projection = ? AND report_id = ?",
                            target.indexName(), reportId);
                    return false;
                }
                jdbc.update("DELETE FROM index_operation WHERE projection = ? AND report_id = ? AND event_id = ?",
                        target.indexName(), reportId, operation.eventId());
                return true;
            }));
        } catch (RuntimeException failure) {
            recordFailure(target, reportId, failure);
            throw failure;
        }
    }

    @Override
    public boolean hasUnfinished(ProjectionTarget target) {
        return Boolean.TRUE.equals(jdbc.queryForObject(
                "SELECT EXISTS (SELECT 1 FROM index_operation WHERE projection = ?)",
                Boolean.class, target.indexName()));
    }

    @Override
    public void rearm(IndexOperation operation) {
        jdbc.update("""
                UPDATE index_operation SET rejected = false, attempts = 0, last_error = NULL
                 WHERE projection = ? AND report_id = ? AND version = ? AND rejected
                   AND document IS NOT DISTINCT FROM ?::jsonb
                """, operation.target().indexName(), operation.reportId(), operation.version(), write(operation.document()));
    }

    @Override
    public List<Key> oldest(int limit) {
        return jdbc.query("SELECT projection, report_id FROM index_operation WHERE NOT rejected ORDER BY enqueued_at LIMIT ?",
                (rs, row) -> new Key(new ProjectionTarget(rs.getString("projection")),
                        rs.getObject("report_id", UUID.class)), limit);
    }

    @Override
    public List<Key> oldest(ProjectionTarget target, int limit) {
        return jdbc.query("""
                SELECT report_id FROM index_operation
                 WHERE projection = ? AND NOT rejected ORDER BY enqueued_at LIMIT ?
                """, (rs, row) -> new Key(target, rs.getObject("report_id", UUID.class)),
                target.indexName(), limit);
    }

    @Override
    public long count() {
        Long count = jdbc.queryForObject("SELECT count(*) FROM index_operation", Long.class);
        return count == null ? 0 : count;
    }

    private void recordFailure(ProjectionTarget target, UUID reportId, RuntimeException failure) {
        try {
            ownTransaction.executeWithoutResult(status -> jdbc.update("""
                    UPDATE index_operation SET attempts = attempts + 1, last_error = ?
                     WHERE projection = ? AND report_id = ?
                    """, failure.getClass().getSimpleName(), target.indexName(), reportId));
        } catch (RuntimeException ignored) {
            // Bookkeeping only; the original failure is what matters to the caller.
        }
    }

    private String write(ReportDocument document) {
        if (document == null) {
            return null;
        }
        try {
            return objectMapper.writeValueAsString(document);
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException("Could not serialize a report document.", exception);
        }
    }

    private ReportDocument read(String json) {
        if (json == null) {
            return null;
        }
        try {
            return objectMapper.readValue(json, ReportDocument.class);
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException("Could not read a pending report document.", exception);
        }
    }
}
