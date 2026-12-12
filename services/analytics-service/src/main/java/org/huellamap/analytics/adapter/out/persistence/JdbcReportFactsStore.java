package org.huellamap.analytics.adapter.out.persistence;

import org.huellamap.analytics.application.port.out.ReportFactsStore;
import org.huellamap.analytics.domain.AgeCategory;
import org.huellamap.analytics.domain.ClosureReason;
import org.huellamap.analytics.domain.DataLevel;
import org.huellamap.analytics.domain.Lifecycle;
import org.huellamap.analytics.domain.ReportAttributes;
import org.huellamap.analytics.domain.ReportFacts;
import org.huellamap.analytics.domain.ReportStatus;
import org.huellamap.analytics.domain.ReportType;
import org.huellamap.analytics.domain.Sex;
import org.huellamap.analytics.domain.SizeCategory;
import org.huellamap.analytics.domain.Species;
import org.springframework.jdbc.core.JdbcTemplate;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.UUID;

public class JdbcReportFactsStore implements ReportFactsStore {
    private final JdbcTemplate jdbc;

    public JdbcReportFactsStore(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /**
     * Serializes writers of one report with a transaction-scoped advisory lock keyed by the report
     * id, so even a report seen for the first time is protected without inserting a placeholder
     * row. The lock is released at commit or rollback. Two ids with the same 64-bit key only
     * serialize each other, which is harmless.
     */
    @Override
    public ReportFacts lock(UUID reportId) {
        jdbc.queryForObject("SELECT pg_advisory_xact_lock(?)", Object.class, lockKey(reportId));
        return jdbc.query("SELECT * FROM report_fact WHERE report_id = ?", (rs, row) -> map(rs, reportId), reportId)
                .stream().findFirst().orElseGet(() -> ReportFacts.empty(reportId));
    }

    static long lockKey(UUID reportId) {
        return reportId.getMostSignificantBits() ^ reportId.getLeastSignificantBits();
    }

    @Override
    public void save(ReportFacts facts) {
        ReportAttributes a = facts.attributes();
        Lifecycle l = facts.lifecycle();
        jdbc.update("""
                INSERT INTO report_fact (report_type, species, sex, size_category, age_category, locality,
                                         locality_key, created_at, valid_until, data_level, attributes_version,
                                         status, closure_reason, closed_at, lifecycle_version, report_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (report_id) DO UPDATE SET
                    report_type = EXCLUDED.report_type, species = EXCLUDED.species, sex = EXCLUDED.sex,
                    size_category = EXCLUDED.size_category, age_category = EXCLUDED.age_category,
                    locality = EXCLUDED.locality, locality_key = EXCLUDED.locality_key,
                    created_at = EXCLUDED.created_at, valid_until = EXCLUDED.valid_until,
                    data_level = EXCLUDED.data_level, attributes_version = EXCLUDED.attributes_version,
                    status = EXCLUDED.status, closure_reason = EXCLUDED.closure_reason,
                    closed_at = EXCLUDED.closed_at, lifecycle_version = EXCLUDED.lifecycle_version,
                    projected_at = now()
                """,
                a == null ? null : a.type().name(),
                a == null ? null : a.species().name(),
                a == null ? null : name(a.sex()),
                a == null ? null : name(a.size()),
                a == null ? null : name(a.age()),
                a == null ? null : a.locality(),
                a == null ? null : a.localityKey(),
                a == null ? null : Timestamp.from(a.createdAt()),
                a == null ? null : timestamp(a.validUntil()),
                a == null ? null : a.level().name(),
                facts.attributesVersion(),
                l == null ? null : l.status().name(),
                l == null ? null : name(l.reason()),
                l == null ? null : timestamp(l.closedAt()),
                facts.lifecycleVersion(),
                facts.reportId());
    }

    private static ReportFacts map(ResultSet rs, UUID reportId) throws SQLException {
        ReportAttributes attributes = null;
        if (rs.getString("report_type") != null) {
            attributes = new ReportAttributes(
                    ReportType.valueOf(rs.getString("report_type")),
                    Species.valueOf(rs.getString("species")),
                    value(Sex.class, rs.getString("sex")),
                    value(SizeCategory.class, rs.getString("size_category")),
                    value(AgeCategory.class, rs.getString("age_category")),
                    rs.getString("locality"),
                    instant(rs, "created_at"),
                    instant(rs, "valid_until"),
                    DataLevel.valueOf(rs.getString("data_level")));
        }
        Lifecycle lifecycle = null;
        if (rs.getString("status") != null) {
            lifecycle = new Lifecycle(ReportStatus.valueOf(rs.getString("status")),
                    value(ClosureReason.class, rs.getString("closure_reason")), instant(rs, "closed_at"));
        }
        return new ReportFacts(reportId, attributes, nullableLong(rs, "attributes_version"),
                lifecycle, nullableLong(rs, "lifecycle_version"));
    }

    private static <E extends Enum<E>> E value(Class<E> type, String name) {
        return name == null ? null : Enum.valueOf(type, name);
    }

    private static String name(Enum<?> value) {
        return value == null ? null : value.name();
    }

    private static Timestamp timestamp(Instant instant) {
        return instant == null ? null : Timestamp.from(instant);
    }

    private static Instant instant(ResultSet rs, String column) throws SQLException {
        Timestamp value = rs.getTimestamp(column);
        return value == null ? null : value.toInstant();
    }

    private static Long nullableLong(ResultSet rs, String column) throws SQLException {
        long value = rs.getLong(column);
        return rs.wasNull() ? null : value;
    }
}
