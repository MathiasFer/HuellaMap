package org.huellamap.reports.external;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.api.ExternalInfo;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.external.AssessedPost.Action;
import org.huellamap.reports.external.AssessedPost.Kind;
import org.huellamap.reports.external.AssessedPost.Match;
import org.huellamap.reports.external.AssessedPost.Proposal;
import org.huellamap.reports.external.AssessedPost.Result;
import org.huellamap.reports.external.AssessedPost.Source;
import org.huellamap.reports.external.AssessedPost.Target;
import org.huellamap.reports.external.ExternalPost.Decision;
import org.huellamap.reports.external.ExternalPost.State;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

@Repository
class ExternalPostRepository {
    private final JdbcTemplate jdbc;
    private final ObjectMapper json;

    ExternalPostRepository(JdbcTemplate jdbc, ObjectMapper json) {
        this.jdbc = jdbc;
        this.json = json;
    }

    /** One message at a time for each post, also before its first row exists. Ends with the transaction. */
    void lock(UUID postId) {
        jdbc.query("SELECT pg_advisory_xact_lock(hashtextextended(?, 80))", row -> {
        }, postId.toString());
    }

    Optional<ExternalPost> find(UUID postId) {
        return jdbc.query("SELECT * FROM external_post WHERE post_id = ?", this::post, postId).stream().findFirst();
    }

    List<ExternalPost> list(Boolean needsReview, State state, int page, int size) {
        return jdbc.query("""
                SELECT * FROM external_post
                 WHERE (?::boolean IS NULL OR needs_review = ?::boolean) AND (?::text IS NULL OR state = ?::text)
                 ORDER BY received_at, post_id LIMIT ? OFFSET ?
                """, this::post, needsReview, needsReview, name(state), name(state), size, (long) page * size);
    }

    List<Decision> decisions(UUID postId) {
        return jdbc.query("SELECT * FROM external_post_decision WHERE post_id = ? ORDER BY id", (row, index) -> new Decision(
                row.getString("action"), row.getInt("revision"), row.getObject("report_id", UUID.class), row.getBoolean("automatic"),
                row.getObject("actor_id", UUID.class), row.getString("note"), row.getTimestamp("created_at").toInstant()), postId);
    }

    /** Inserts the post or replaces its content with the new revision. */
    void save(AssessedPost post, PublicationPolicy.Evaluation policy, boolean needsReview) {
        Target duplicate = post.duplicateOf();
        jdbc.update("""
                INSERT INTO external_post (post_id, event_id, correlation_id, revision, needs_review, result, duplicate_kind,
                    duplicate_id, policy_action, policy_version, reasons, matches, versions, proposal, sources, posted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?::jsonb, ?::jsonb, ?::jsonb, ?::jsonb, ?)
                ON CONFLICT (post_id) DO UPDATE SET event_id = excluded.event_id, correlation_id = excluded.correlation_id,
                    revision = excluded.revision, needs_review = excluded.needs_review, result = excluded.result,
                    duplicate_kind = excluded.duplicate_kind, duplicate_id = excluded.duplicate_id,
                    policy_action = excluded.policy_action, policy_version = excluded.policy_version, reasons = excluded.reasons,
                    matches = excluded.matches, versions = excluded.versions, proposal = excluded.proposal,
                    sources = excluded.sources, posted_at = excluded.posted_at, updated_at = now()
                """, post.postId(), post.eventId(), post.correlationId(), post.revision(), needsReview, post.result().name(),
                duplicate == null ? null : duplicate.kind().name(), duplicate == null ? null : duplicate.id(), policy.action().name(),
                PublicationPolicy.VERSION, write(policy.reasons()), write(post.matches()), write(post.versions()),
                write(post.proposal()), write(post.sources()), Timestamp.from(post.postedAt()));
    }

    /** A withdrawn post only remembers which revision was the last. */
    void skipTo(UUID postId, int revision) {
        jdbc.update("UPDATE external_post SET revision = ?, updated_at = now() WHERE post_id = ?", revision, postId);
    }

    void finish(UUID postId, State state, UUID reportId) {
        jdbc.update("UPDATE external_post SET state = ?, needs_review = false, report_id = ?, updated_at = now() WHERE post_id = ?",
                state.name(), reportId, postId);
    }

    void withdraw(UUID postId) {
        jdbc.update("DELETE FROM report_source WHERE post_id = ?", postId);
        jdbc.update("""
                UPDATE external_post SET state = 'WITHDRAWN', needs_review = false, proposal = NULL, sources = '[]', matches = '[]',
                       updated_at = now()
                 WHERE post_id = ?
                """, postId);
    }

    void record(UUID postId, int revision, String action, UUID reportId, boolean automatic, UUID actorId, String note) {
        jdbc.update("""
                INSERT INTO external_post_decision (post_id, revision, action, report_id, automatic, actor_id, note)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """, postId, revision, action, reportId, automatic, actorId, note);
    }

    void markExternal(UUID reportId, UUID postId) {
        jdbc.update("INSERT INTO external_report (report_id, post_id) VALUES (?, ?)", reportId, postId);
    }

    void addSources(UUID reportId, UUID postId, List<Source> sources) {
        for (Source source : sources) {
            jdbc.update("""
                    INSERT INTO report_source (report_id, url, platform, name, published_at, post_id) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT DO NOTHING
                    """, reportId, source.url(), source.platform(), source.name(), Timestamp.from(source.publishedAt()), postId);
        }
    }

    void relate(UUID reportId, UUID relatedId) {
        jdbc.update("INSERT INTO related_report (report_id, related_id) VALUES (?, ?) ON CONFLICT DO NOTHING", reportId, relatedId);
    }

    /** The report of a match. An external one is the report that was published from it, if any. */
    Optional<UUID> reportOf(Kind kind, UUID id) {
        String query = kind == Kind.NATIVE ? "SELECT id FROM reports WHERE id = ?"
                : "SELECT report_id FROM external_post WHERE post_id = ? AND state IN ('PUBLISHED', 'SOURCE_ADDED') AND report_id IS NOT NULL";
        return jdbc.queryForList(query, UUID.class, id).stream().findFirst();
    }

    /** Locks the report, so that it cannot be closed until the source is added. */
    boolean isOpen(UUID reportId, ReportType type) {
        return !jdbc.queryForList("""
                SELECT id FROM reports WHERE id = ? AND status = 'PUBLISHED' AND valid_until > now() AND type = ? FOR SHARE
                """, UUID.class, reportId, name(type)).isEmpty();
    }

    boolean isPublished(UUID reportId) {
        return !jdbc.queryForList("SELECT id FROM reports WHERE id = ? AND status = 'PUBLISHED' FOR UPDATE", UUID.class, reportId).isEmpty();
    }

    boolean autoPublish() {
        return Boolean.TRUE.equals(jdbc.queryForObject("SELECT auto_publish FROM external_setting", Boolean.class));
    }

    void autoPublish(boolean enabled, UUID actorId) {
        jdbc.update("UPDATE external_setting SET auto_publish = ?, updated_by = ?, updated_at = now()", enabled, actorId);
    }

    /** What the policy would have done against what happened. */
    List<Map<String, Object>> evaluation() {
        return jdbc.queryForList("""
                SELECT policy_version AS "policyVersion", policy_action AS "policyAction", state, count(*) AS posts
                  FROM external_post GROUP BY 1, 2, 3 ORDER BY 1, 2, 3
                """);
    }

    ExternalInfo info(UUID reportId) {
        boolean external = !jdbc.queryForList("SELECT 1 FROM external_report WHERE report_id = ?", reportId).isEmpty();
        List<ExternalInfo.Source> sources = jdbc.query("""
                SELECT platform, url, name, published_at FROM report_source WHERE report_id = ? ORDER BY published_at, url
                """, (row, index) -> new ExternalInfo.Source(row.getString("platform"), row.getString("url"), row.getString("name"),
                row.getTimestamp("published_at").toInstant()), reportId);
        return external || !sources.isEmpty() ? new ExternalInfo(external, sources) : null;
    }

    private ExternalPost post(ResultSet row, int index) throws SQLException {
        String duplicate = row.getString("duplicate_kind");
        return new ExternalPost(row.getObject("post_id", UUID.class), row.getInt("revision"), State.valueOf(row.getString("state")),
                row.getBoolean("needs_review"), Result.valueOf(row.getString("result")),
                duplicate == null ? null : new Target(Kind.valueOf(duplicate), row.getObject("duplicate_id", UUID.class)),
                Action.valueOf(row.getString("policy_action")), row.getString("policy_version"),
                read(row.getString("reasons"), new TypeReference<List<String>>() {
                }), read(row.getString("matches"), new TypeReference<List<Match>>() {
                }), read(row.getString("versions"), new TypeReference<Map<String, String>>() {
                }), read(row.getString("proposal"), new TypeReference<Proposal>() {
                }), read(row.getString("sources"), new TypeReference<List<Source>>() {
                }), instant(row, "posted_at"), row.getObject("report_id", UUID.class), instant(row, "received_at"),
                instant(row, "updated_at"), null);
    }

    private static Instant instant(ResultSet row, String column) throws SQLException {
        return row.getTimestamp(column).toInstant();
    }

    private static String name(Enum<?> value) {
        return value == null ? null : value.name();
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
            return text == null ? null : json.readValue(text, type);
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException(exception);
        }
    }
}
