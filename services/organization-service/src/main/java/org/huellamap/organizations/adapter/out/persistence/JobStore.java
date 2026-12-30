package org.huellamap.organizations.adapter.out.persistence;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.organizations.domain.RowError;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

/** Batches, exports, webhook deliveries and the daily use of each organization. */
@Repository
public class JobStore {
    public enum BatchStatus {QUEUED, PROCESSING, COMPLETED, FAILED, CANCELLED}

    public enum ExportStatus {QUEUED, READY, FAILED, CANCELLED, EXPIRED}

    public record Batch(UUID organizationId, UUID id, UUID submittedBy, String sha256, String objectKey, BatchStatus status,
                        int total, int created, int rejected, Instant createdAt, Instant finishedAt) {
    }

    public record RowResult(int row, String status, UUID reportId, List<RowError> errors) {
    }

    public record Filters(List<String> types, List<String> species, String locality, LocalDate publishedFrom,
                          LocalDate publishedTo) {
    }

    public record Export(UUID id, UUID organizationId, UUID requestedBy, Filters filters, ExportStatus status,
                         String objectKey, Integer items, boolean truncated, Instant createdAt, Instant finishedAt) {
    }

    public record Delivery(UUID id, String event, String body) {
    }

    private static final String SELECT_BATCH = """
            SELECT b.*, c.total, c.created, c.rejected FROM batch b CROSS JOIN LATERAL (
                SELECT count(*) AS total, count(*) FILTER (WHERE r.status = 'CREATED') AS created,
                       count(*) FILTER (WHERE r.status = 'REJECTED') AS rejected
                FROM batch_row r WHERE r.organization_id = b.organization_id AND r.batch_id = b.id) c
            """;
    private final JdbcClient jdbc;
    private final ObjectMapper json;

    public JobStore(JdbcClient jdbc, ObjectMapper json) {
        this.jdbc = jdbc;
        this.json = json;
    }

    /** Adds to the use of the day, unless it would pass the limit. */
    public boolean consume(UUID organization, LocalDate day, String kind, int amount, int limit) {
        return amount <= limit && jdbc.sql("""
                INSERT INTO quota_usage (organization_id, day, kind, used) VALUES (?, ?, ?, ?)
                ON CONFLICT (organization_id, day, kind) DO UPDATE SET used = quota_usage.used + excluded.used
                WHERE quota_usage.used + excluded.used <= ?
                """).params(organization, day, kind, amount, limit).update() == 1;
    }

    public int used(UUID organization, LocalDate day, String kind) {
        return jdbc.sql("SELECT used FROM quota_usage WHERE organization_id = ? AND day = ? AND kind = ?")
                .params(organization, day, kind).query(Integer.class).optional().orElse(0);
    }

    // ---- Batches -----------------------------------------------------------------------------

    public Optional<Batch> batch(UUID organization, UUID id) {
        return jdbc.sql(SELECT_BATCH + "WHERE b.organization_id = ? AND b.id = ?").params(organization, id)
                .query((row, number) -> batch(row)).optional();
    }

    public List<Batch> batches(UUID organization, int page, int size) {
        return jdbc.sql(SELECT_BATCH + "WHERE b.organization_id = ? ORDER BY b.created_at DESC, b.id LIMIT ? OFFSET ?")
                .params(organization, size, (long) page * size).query((row, number) -> batch(row)).list();
    }

    private static Batch batch(ResultSet row) throws SQLException {
        return new Batch(row.getObject("organization_id", UUID.class), row.getObject("id", UUID.class),
                row.getObject("submitted_by", UUID.class), row.getString("sha256"), row.getString("object_key"),
                BatchStatus.valueOf(row.getString("status")), row.getInt("total"), row.getInt("created"),
                row.getInt("rejected"), instant(row, "created_at"), instant(row, "finished_at"));
    }

    /** False if the identifier or the same file already exist. */
    public boolean insertBatch(UUID organization, UUID id, UUID account, String sha256, String objectKey) {
        return jdbc.sql("""
                INSERT INTO batch (organization_id, id, submitted_by, sha256, object_key, status)
                VALUES (?, ?, ?, ?, ?, 'QUEUED') ON CONFLICT DO NOTHING
                """).params(organization, id, account, sha256, objectKey).update() == 1;
    }

    /** Only a batch that stopped before the end can start again. */
    public boolean restartBatch(UUID organization, UUID id, String objectKey) {
        return jdbc.sql("""
                UPDATE batch SET status = 'QUEUED', finished_at = NULL, object_key = ?
                WHERE organization_id = ? AND id = ? AND status IN ('FAILED', 'CANCELLED')
                """).params(objectKey, organization, id).update() == 1;
    }

    public void batchStatus(UUID organization, UUID id, BatchStatus status) {
        jdbc.sql("""
                UPDATE batch SET status = ?, finished_at = CASE WHEN ? THEN now() END
                WHERE organization_id = ? AND id = ?
                """).params(status.name(), status.ordinal() >= BatchStatus.COMPLETED.ordinal(), organization, id).update();
    }

    public void insertRow(UUID organization, UUID batch, int number, List<RowError> errors) {
        jdbc.sql("""
                INSERT INTO batch_row (organization_id, batch_id, row_number, status, errors) VALUES (?, ?, ?, ?, ?::jsonb)
                """).params(java.util.Arrays.asList(organization, batch, number, errors.isEmpty() ? "PENDING" : "REJECTED",
                errors.isEmpty() ? null : write(errors))).update();
    }

    public List<Integer> pendingRows(UUID organization, UUID batch) {
        return jdbc.sql("""
                SELECT row_number FROM batch_row WHERE organization_id = ? AND batch_id = ? AND status = 'PENDING'
                ORDER BY row_number
                """).params(organization, batch).query(Integer.class).list();
    }

    public void rowDone(UUID organization, UUID batch, int number, UUID reportId, List<RowError> errors) {
        jdbc.sql("""
                UPDATE batch_row SET status = ?, report_id = ?, errors = ?::jsonb
                WHERE organization_id = ? AND batch_id = ? AND row_number = ?
                """).params(java.util.Arrays.asList(reportId == null ? "REJECTED" : "CREATED", reportId,
                reportId == null ? write(errors) : null, organization, batch, number)).update();
    }

    public List<RowResult> rows(UUID organization, UUID batch, String status, int page, int size) {
        return jdbc.sql("""
                SELECT * FROM batch_row WHERE organization_id = ? AND batch_id = ? AND (?::text IS NULL OR status = ?)
                ORDER BY row_number LIMIT ? OFFSET ?
                """).params(java.util.Arrays.asList(organization, batch, status, status, size, (long) page * size))
                .query((row, number) -> new RowResult(row.getInt("row_number"), row.getString("status"),
                        row.getObject("report_id", UUID.class), row.getString("errors") == null ? List.of()
                        : read(row.getString("errors"), new TypeReference<List<RowError>>() { }))).list();
    }

    // ---- Exports -----------------------------------------------------------------------------

    public void insertExport(UUID id, UUID organization, UUID account, Filters filters) {
        jdbc.sql("INSERT INTO report_export (id, organization_id, requested_by, filters) VALUES (?, ?, ?, ?::jsonb)")
                .params(id, organization, account, write(filters)).update();
    }

    public Optional<Export> export(UUID organization, UUID id) {
        return jdbc.sql("SELECT * FROM report_export WHERE organization_id = ? AND id = ?").params(organization, id)
                .query((row, number) -> export(row)).optional();
    }

    public List<Export> exports(UUID organization, int page, int size) {
        return jdbc.sql("SELECT * FROM report_export WHERE organization_id = ? ORDER BY created_at DESC, id LIMIT ? OFFSET ?")
                .params(organization, size, (long) page * size).query((row, number) -> export(row)).list();
    }

    private Export export(ResultSet row) throws SQLException {
        return new Export(row.getObject("id", UUID.class), row.getObject("organization_id", UUID.class),
                row.getObject("requested_by", UUID.class),
                read(row.getString("filters"), new TypeReference<Filters>() { }),
                ExportStatus.valueOf(row.getString("status")), row.getString("object_key"),
                row.getObject("items", Integer.class), row.getBoolean("truncated"), instant(row, "created_at"),
                instant(row, "finished_at"));
    }

    public void finishExport(UUID id, ExportStatus status, String objectKey, Integer items, boolean truncated) {
        jdbc.sql("""
                UPDATE report_export SET status = ?, object_key = ?, items = ?, truncated = ?, finished_at = now() WHERE id = ?
                """).params(java.util.Arrays.asList(status.name(), objectKey, items, truncated, id)).update();
    }

    // ---- Webhooks ----------------------------------------------------------------------------

    public void insertDelivery(UUID id, UUID organization, String event, String body) {
        jdbc.sql("INSERT INTO webhook_delivery (id, organization_id, event, body) VALUES (?, ?, ?, ?)")
                .params(id, organization, event, body).update();
    }

    public Optional<Delivery> delivery(UUID id) {
        return jdbc.sql("SELECT id, event, body FROM webhook_delivery WHERE id = ? AND status = 'PENDING'").param(id)
                .query((row, number) -> new Delivery(id, row.getString("event"), row.getString("body"))).optional();
    }

    public void deliveryStatus(UUID id, String status) {
        jdbc.sql("UPDATE webhook_delivery SET status = ?, finished_at = now() WHERE id = ?").params(status, id).update();
    }

    // ---- Retention ---------------------------------------------------------------------------

    /** Files of finished work that are older than the retention. */
    public List<String> oldFiles(Duration age) {
        return jdbc.sql("""
                SELECT object_key FROM batch WHERE object_key IS NOT NULL AND finished_at < now() - make_interval(secs => ?)
                UNION ALL SELECT object_key FROM report_export WHERE object_key IS NOT NULL
                          AND finished_at < now() - make_interval(secs => ?)
                """).params(age.toSeconds(), age.toSeconds()).query(String.class).list();
    }

    public void forgetFile(String key) {
        jdbc.sql("UPDATE batch SET object_key = NULL WHERE object_key = ?").param(key).update();
        jdbc.sql("UPDATE report_export SET object_key = NULL, status = 'EXPIRED' WHERE object_key = ?").param(key).update();
    }

    public void purge() {
        jdbc.sql("DELETE FROM webhook_delivery WHERE finished_at < now() - interval '30 days'").update();
        jdbc.sql("DELETE FROM quota_usage WHERE day < current_date - 30").update();
        jdbc.sql("DELETE FROM invitation WHERE expires_at < now() - interval '30 days'").update();
    }

    private static Instant instant(ResultSet row, String column) throws SQLException {
        Timestamp value = row.getTimestamp(column);
        return value == null ? null : value.toInstant();
    }

    private String write(Object value) {
        try {
            return json.writeValueAsString(value);
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException(exception);
        }
    }

    private <T> T read(String text, TypeReference<T> type) {
        try {
            return json.readValue(text, type);
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException(exception);
        }
    }
}
