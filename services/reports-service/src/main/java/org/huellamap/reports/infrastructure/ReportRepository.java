package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.api.CreateReportRequest;
import org.huellamap.reports.api.ReportImageResponse;
import org.huellamap.reports.api.ReportResponse;
import org.huellamap.reports.api.UpdateReportRequest;
import org.huellamap.reports.domain.ClosureReason;
import org.huellamap.reports.domain.ReportStatus;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Sex;
import org.huellamap.reports.domain.Species;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.sql.Array;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.Statement;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import static org.huellamap.reports.domain.ReportLocation.approximateCoordinate;
import static org.springframework.http.HttpStatus.CONFLICT;

@Repository
public class ReportRepository {
    private static final String SELECT_REPORT = """
            SELECT r.id, r.publisher_id, r.type, r.species, r.sex, r.size, r.age_range, r.breed,
                   r.colors, r.description, ST_Y(r.location::geometry) AS latitude,
                   ST_X(r.location::geometry) AS longitude, r.location_accuracy_meters,
                   l.name AS locality, r.status, r.closure_reason, r.valid_until,
                   r.created_at, r.updated_at
            FROM reports r
            LEFT JOIN locality l ON l.id = r.locality_id
            """;

    private final JdbcTemplate jdbc;
    private final NamedParameterJdbcTemplate namedJdbc;
    private final ObjectMapper objectMapper;

    public ReportRepository(JdbcTemplate jdbc, NamedParameterJdbcTemplate namedJdbc, ObjectMapper objectMapper) {
        this.jdbc = jdbc;
        this.namedJdbc = namedJdbc;
        this.objectMapper = objectMapper;
    }

    @Transactional
    public ReportResponse create(UUID publisherId, CreateReportRequest request, List<StoredImage> images,
                                 Instant validUntil) {
        return create(UUID.randomUUID(), publisherId, request, images, validUntil, publisherId, "USER");
    }

    /** @param actorId who creates it, when it is not the publisher */
    @Transactional
    public ReportResponse create(UUID reportId, UUID publisherId, CreateReportRequest request, List<StoredImage> images,
                                 Instant validUntil, UUID actorId, String source) {
        UUID localityId = ensureLocality(request.locality());
        jdbc.update(connection -> {
            PreparedStatement statement = connection.prepareStatement("""
                    INSERT INTO reports (id, publisher_id, type, species, sex, size, age_range, colors,
                        description, location, location_accuracy_meters, locality_id, valid_until, breed)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CASE
                        WHEN ?::double precision IS NULL OR ?::double precision IS NULL THEN NULL
                        ELSE ST_SetSRID(ST_MakePoint(?, ?), 4326)::geography END, ?, ?, ?, NULLIF(?, ''))
                    """, Statement.NO_GENERATED_KEYS);
            statement.setObject(1, reportId);
            statement.setObject(2, publisherId);
            statement.setString(3, request.type().name());
            statement.setString(4, request.species().name());
            statement.setString(5, request.sex().name());
            statement.setString(6, request.size());
            statement.setString(7, request.ageRange());
            statement.setArray(8, connection.createArrayOf("text", request.colors().toArray()));
            statement.setString(9, request.description());
            if (request.latitude() == null) {
                statement.setNull(10, Types.DOUBLE);
                statement.setNull(11, Types.DOUBLE);
                statement.setNull(12, Types.DOUBLE);
                statement.setNull(13, Types.DOUBLE);
                statement.setNull(14, Types.DOUBLE);
            } else {
                statement.setDouble(10, request.latitude());
                statement.setDouble(11, request.longitude());
                statement.setDouble(12, approximateCoordinate(request.longitude()));
                statement.setDouble(13, approximateCoordinate(request.latitude()));
                statement.setDouble(14, Math.max(request.locationAccuracyMeters(), 50));
            }
            statement.setObject(15, localityId);
            statement.setTimestamp(16, Timestamp.from(validUntil));
            statement.setString(17, request.breed() == null ? null : request.breed().strip());
            return statement;
        });
        for (StoredImage image : images) {
            jdbc.update("""
                    INSERT INTO report_images (id, report_id, object_key, content_type, size_bytes, public_display)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """, image.id(), reportId, image.key(), image.contentType(), image.sizeBytes(), image.publicDisplay());
        }
        addProvenance(reportId, actorId, List.of("type", "species", "sex", "size", "ageRange",
                "colors", "description", "location", "locationAccuracyMeters", "validUntil", "locality"), source);
        if (request.breed() != null && !request.breed().isBlank()) {
            addProvenance(reportId, actorId, List.of("breed"), source);
        }
        jdbc.update("""
                INSERT INTO report_status_history (report_id, new_status, actor_id)
                VALUES (?, 'PUBLISHED', ?)
                """, reportId, actorId);
        return recordChange(reportId, "ReportCreated");
    }

    public Optional<ReportResponse> findById(UUID reportId) {
        List<ReportResponse> reports = jdbc.query(SELECT_REPORT + " WHERE r.id = ?", reportRowMapper(), reportId);
        if (reports.isEmpty()) {
            return Optional.empty();
        }
        return Optional.of(withImages(reports).getFirst());
    }

    public List<ReportResponse> search(
            ReportType type,
            Species species,
            String locality,
            Double nearLatitude,
            Double nearLongitude,
            Double radiusMeters,
            int page,
            int size) {
        MapSqlParameterSource parameters = new MapSqlParameterSource()
                .addValue("type", type == null ? null : type.name(), Types.VARCHAR)
                .addValue("species", species == null ? null : species.name(), Types.VARCHAR)
                .addValue("locality", locality == null || locality.isBlank() ? null : locality.trim(), Types.VARCHAR)
                .addValue("nearLatitude", nearLatitude, Types.DOUBLE)
                .addValue("nearLongitude", nearLongitude, Types.DOUBLE)
                .addValue("radiusMeters", radiusMeters, Types.DOUBLE)
                .addValue("limit", size)
                .addValue("offset", page * size);
        List<ReportResponse> reports = namedJdbc.query(SELECT_REPORT + """
                WHERE r.status = 'PUBLISHED'
                  AND r.valid_until > now()
                  AND (:type IS NULL OR r.type = :type)
                  AND (:species IS NULL OR r.species = :species)
                  AND (:locality IS NULL OR lower(l.name) = lower(:locality))
                  AND (:nearLatitude IS NULL OR ST_DWithin(
                      r.location,
                      ST_SetSRID(ST_MakePoint(:nearLongitude, :nearLatitude), 4326)::geography,
                      :radiusMeters))
                ORDER BY r.created_at DESC
                LIMIT :limit OFFSET :offset
                """, parameters, reportRowMapper());
        return withImages(reports);
    }

    public List<ReportResponse> findByPublisher(UUID publisherId, int page, int size) {
        List<ReportResponse> reports = jdbc.query(SELECT_REPORT + """
                WHERE r.publisher_id = ?
                ORDER BY r.created_at DESC
                LIMIT ? OFFSET ?
                """, reportRowMapper(), publisherId, size, page * size);
        return withImages(reports);
    }

    public Optional<UUID> findPublisherId(UUID reportId) {
        return jdbc.query("SELECT publisher_id FROM reports WHERE id = ?", (rs, row) -> rs.getObject(1, UUID.class), reportId)
                .stream().findFirst();
    }

    @Transactional
    public ReportResponse update(UUID reportId, UUID actorId, UpdateReportRequest request) {
        UUID localityId = ensureLocality(request.locality());
        boolean clearCoordinates = Boolean.TRUE.equals(request.clearCoordinates());
        int updated = jdbc.update(connection -> {
            PreparedStatement statement = connection.prepareStatement("""
                    UPDATE reports SET
                        size = COALESCE(?::varchar, size),
                        age_range = COALESCE(?::varchar, age_range),
                        breed = CASE WHEN ?::varchar IS NULL THEN breed ELSE NULLIF(?, '') END,
                        sex = COALESCE(?::varchar, sex),
                        species = COALESCE(?::varchar, species),
                        colors = CASE WHEN ?::text[] IS NULL THEN colors ELSE ?::text[] END,
                        description = COALESCE(?::varchar, description),
                        location = CASE
                            WHEN ?::boolean THEN NULL
                            WHEN ?::double precision IS NULL OR ?::double precision IS NULL THEN location
                            ELSE ST_SetSRID(ST_MakePoint(?, ?), 4326)::geography END,
                        location_accuracy_meters = CASE
                            WHEN ?::boolean THEN NULL
                            ELSE COALESCE(?::double precision, location_accuracy_meters) END,
                        valid_until = COALESCE(?::timestamptz, valid_until),
                        locality_id = COALESCE(?, locality_id),
                        updated_at = now(),
                        version = version + 1
                    WHERE id = ? AND status = 'PUBLISHED'
                    """);
            int index = 1;
            statement.setString(index++, request.size());
            statement.setString(index++, request.ageRange());
            String breed = request.breed() == null ? null : request.breed().strip();
            statement.setString(index++, breed);
            statement.setString(index++, breed);
            statement.setString(index++, enumName(request.sex()));
            statement.setString(index++, enumName(request.species()));
            if (request.colors() == null) {
                statement.setNull(index++, Types.ARRAY);
                statement.setNull(index++, Types.ARRAY);
            } else {
                Array colors = connection.createArrayOf("text", request.colors().toArray(String[]::new));
                statement.setArray(index++, colors);
                statement.setArray(index++, colors);
            }
            statement.setString(index++, request.description());
            statement.setBoolean(index++, clearCoordinates);
            if (request.latitude() == null) statement.setNull(index++, Types.DOUBLE);
            else statement.setDouble(index++, request.latitude());
            if (request.longitude() == null) statement.setNull(index++, Types.DOUBLE);
            else statement.setDouble(index++, request.longitude());
            if (request.longitude() == null) statement.setNull(index++, Types.DOUBLE);
            else statement.setDouble(index++, approximateCoordinate(request.longitude()));
            if (request.latitude() == null) statement.setNull(index++, Types.DOUBLE);
            else statement.setDouble(index++, approximateCoordinate(request.latitude()));
            statement.setBoolean(index++, clearCoordinates);
            if (request.locationAccuracyMeters() == null) statement.setNull(index++, Types.DOUBLE);
            else statement.setDouble(index++, Math.max(request.locationAccuracyMeters(), 50));
            if (request.validUntil() == null) statement.setNull(index++, Types.TIMESTAMP_WITH_TIMEZONE);
            else statement.setTimestamp(index++, Timestamp.from(request.validUntil()));
            statement.setObject(index++, localityId);
            statement.setObject(index, reportId);
            return statement;
        });
        if (updated == 0) {
            throw new ResponseStatusException(CONFLICT, "Only published reports can be edited.");
        }

        List<String> changed = changedFields(request);
        if (!changed.isEmpty()) {
            addProvenance(reportId, actorId, changed, "USER");
        }
        return recordChange(reportId, "ReportUpdated");
    }

    @Transactional
    public ReportResponse close(UUID reportId, UUID actorId, ClosureReason reason, String note) {
        String status = reason == ClosureReason.REMOVED ? ReportStatus.REMOVED.name() : ReportStatus.CLOSED.name();
        int updated = jdbc.update("""
                UPDATE reports
                   SET status = ?, closure_reason = ?, updated_at = now(), version = version + 1
                 WHERE id = ? AND status = 'PUBLISHED'
                """, status, reason.name(), reportId);
        if (updated == 0) {
            throw new ResponseStatusException(CONFLICT, "Only published reports can be closed.");
        }
        jdbc.update("""
                INSERT INTO report_status_history (report_id, old_status, new_status, closure_reason, note, actor_id)
                VALUES (?, 'PUBLISHED', ?, ?, ?, ?)
                """, reportId, status, reason.name(), note, actorId);
        return recordChange(reportId, "ReportClosed");
    }

    public Optional<ImageObject> findImage(UUID reportId, UUID imageId) {
        return jdbc.query("""
                SELECT r.publisher_id, i.object_key, i.content_type, r.status, r.valid_until, i.public_display
                  FROM reports r JOIN report_images i ON i.report_id = r.id
                 WHERE r.id = ? AND i.id = ?
                """, (rs, row) -> new ImageObject(
                rs.getObject("publisher_id", UUID.class),
                rs.getString("object_key"),
                rs.getString("content_type"),
                ReportStatus.valueOf(rs.getString("status")),
                rs.getTimestamp("valid_until").toInstant(),
                rs.getBoolean("public_display")), reportId, imageId).stream().findFirst();
    }

    public boolean hasProcessedEvent(UUID eventId) {
        return Boolean.TRUE.equals(jdbc.queryForObject(
                "SELECT EXISTS(SELECT 1 FROM processed_event WHERE event_id = ?)", Boolean.class, eventId));
    }

    @Transactional
    public void markEventProcessed(UUID eventId) {
        jdbc.update("INSERT INTO processed_event (event_id) VALUES (?) ON CONFLICT DO NOTHING", eventId);
        resolveFailedEvent(eventId);
    }

    /** True while a failed delivery for this event is scheduled or dead-lettered. */
    public boolean hasOpenFailedEvent(UUID eventId) {
        return Boolean.TRUE.equals(jdbc.queryForObject(
                "SELECT EXISTS(SELECT 1 FROM failed_event WHERE event_id = ? AND resolved_at IS NULL)",
                Boolean.class, eventId));
    }

    /**
     * Stores the first failed delivery of an event. {@code nextAttemptAt == null} dead-letters it.
     * An unresolved row for the same event is left untouched: recovery already owns it.
     */
    @Transactional
    public void recordFailedEvent(UUID eventId, String eventType, String payload, String diagnostic,
                                  FailureKind kind, int attempts, Instant nextAttemptAt) {
        jdbc.update("""
                INSERT INTO failed_event (event_id, event_type, payload, attempts, unavailable_retries,
                                          last_error, last_failure_kind, next_attempt_at, dead_lettered_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, CASE WHEN ?::timestamptz IS NULL THEN now() END)
                ON CONFLICT (event_id) WHERE resolved_at IS NULL AND event_id IS NOT NULL DO NOTHING
                """, eventId, eventType, payload, attempts, kind == FailureKind.UNAVAILABLE ? 1 : 0,
                truncate(diagnostic), kind.name(), timestamp(nextAttemptAt), timestamp(nextAttemptAt));
    }

    /** Claims due retries. The lease prevents a concurrent instance from delivering the same row. */
    public List<FailedEventRecord> claimFailedEvents(int limit) {
        return jdbc.query("""
                WITH candidate AS (
                    SELECT id FROM failed_event
                     WHERE resolved_at IS NULL
                       AND dead_lettered_at IS NULL
                       AND next_attempt_at IS NOT NULL
                       AND next_attempt_at <= now()
                     ORDER BY next_attempt_at
                     FOR UPDATE SKIP LOCKED
                     LIMIT ?
                )
                UPDATE failed_event event
                   SET next_attempt_at = now() + interval '2 minutes',
                       updated_at = now()
                  FROM candidate
                 WHERE event.id = candidate.id
                 RETURNING event.id, event.event_id, event.payload, event.attempts, event.unavailable_retries
                """, (rs, row) -> new FailedEventRecord(
                rs.getObject("id", UUID.class),
                rs.getObject("event_id", UUID.class),
                rs.getString("payload"),
                rs.getInt("attempts"),
                rs.getInt("unavailable_retries")), Math.max(1, limit));
    }

    public Optional<FailedEventRecord> claimFailedEvent() {
        return claimFailedEvents(1).stream().findFirst();
    }

    @Transactional
    public void resolveFailedEvent(UUID eventId) {
        jdbc.update("""
                UPDATE failed_event
                   SET resolved_at = now(), next_attempt_at = NULL, updated_at = now()
                 WHERE event_id = ? AND resolved_at IS NULL
                """, eventId);
    }

    @Transactional
    public void markFailedEventResolved(UUID failedEventId) {
        jdbc.update("""
                UPDATE failed_event
                   SET resolved_at = now(), next_attempt_at = NULL, updated_at = now()
                 WHERE id = ? AND resolved_at IS NULL
                """, failedEventId);
    }

    /** Records another failed attempt. {@code nextAttemptAt == null} moves the row to the dead letter. */
    @Transactional
    public void recordRetryFailure(UUID failedEventId, String diagnostic, FailureKind kind, int attempts,
                                   int unavailableRetries, Instant nextAttemptAt) {
        jdbc.update("""
                UPDATE failed_event
                   SET last_error = ?, last_failure_kind = ?, attempts = ?, unavailable_retries = ?,
                       next_attempt_at = ?,
                       dead_lettered_at = CASE WHEN ?::timestamptz IS NULL THEN now() END,
                       updated_at = now()
                 WHERE id = ? AND resolved_at IS NULL
                """, truncate(diagnostic), kind.name(), attempts, unavailableRetries,
                timestamp(nextAttemptAt), timestamp(nextAttemptAt), failedEventId);
    }

    /** Dead-lettered rows: unresolved, unscheduled and waiting for an operator. */
    public int countDeadLetters() {
        Integer count = jdbc.queryForObject(
                "SELECT count(*) FROM failed_event WHERE resolved_at IS NULL AND dead_lettered_at IS NOT NULL",
                Integer.class);
        return count == null ? 0 : count;
    }

    private static String truncate(String diagnostic) {
        return diagnostic == null ? null : diagnostic.substring(0, Math.min(1000, diagnostic.length()));
    }

    public Optional<OutboxRecord> claimOutboxRecord() {
        return jdbc.query("""
                WITH candidate AS (
                    SELECT pending.id FROM outbox_event pending
                     WHERE pending.published_at IS NULL AND pending.parked_at IS NULL
                       AND (pending.claimed_until IS NULL OR pending.claimed_until < now())
                       AND NOT EXISTS (
                           SELECT 1 FROM outbox_event earlier
                           WHERE earlier.aggregate_id = pending.aggregate_id
                             AND earlier.published_at IS NULL AND earlier.parked_at IS NULL
                             AND (earlier.created_at, earlier.id) < (pending.created_at, pending.id)
                       )
                     ORDER BY pending.created_at, pending.id
                     FOR UPDATE OF pending SKIP LOCKED
                    LIMIT 1
                )
                UPDATE outbox_event event
                   SET claimed_until = now() + interval '2 minutes',
                       attempts = attempts + 1
                  FROM candidate
                 WHERE event.id = candidate.id
                RETURNING event.id, event.aggregate_id, event.event_type, event.payload::text, event.created_at, event.attempts
                """, (rs, row) -> new OutboxRecord(
                rs.getObject("id", UUID.class),
                rs.getObject("aggregate_id", UUID.class),
                rs.getString("event_type"),
                rs.getString("payload"), rs.getTimestamp("created_at").toInstant(), rs.getInt("attempts"))).stream().findFirst();
    }

    @Transactional
    public void markOutboxPublished(OutboxRecord record) {
        jdbc.update("""
                UPDATE outbox_event
                   SET published_at = now(), claimed_until = NULL, last_error = NULL
                 WHERE id = ? AND attempts = ? AND published_at IS NULL AND parked_at IS NULL
                """, record.id(), record.attempts());
    }

    @Transactional
    public void markOutboxFailure(OutboxRecord record, String diagnostic, boolean terminal) {
        jdbc.update("""
                UPDATE outbox_event SET claimed_until = NULL, last_error = ?,
                       parked_at = CASE WHEN ? THEN now() ELSE NULL END
                 WHERE id = ? AND attempts = ? AND published_at IS NULL AND parked_at IS NULL
                """, diagnostic, terminal, record.id(), record.attempts());
    }

    private UUID ensureLocality(String locality) {
        if (locality == null || locality.isBlank()) {
            return null;
        }
        jdbc.update("INSERT INTO locality (name) VALUES (?) ON CONFLICT (name) DO NOTHING", locality.trim());
        return jdbc.queryForObject("SELECT id FROM locality WHERE name = ?", UUID.class, locality.trim());
    }

    /** One query for the photos of the whole page, not one for each report. */
    private List<ReportResponse> withImages(List<ReportResponse> reports) {
        if (reports.isEmpty()) {
            return reports;
        }
        Map<UUID, List<ReportImageResponse>> images = new HashMap<>();
        namedJdbc.query("""
                SELECT report_id, id, content_type, size_bytes, created_at, public_display
                  FROM report_images
                 WHERE report_id IN (:reports)
                 ORDER BY created_at
                """, new MapSqlParameterSource("reports", reports.stream().map(ReportResponse::id).toList()), rs -> {
            images.computeIfAbsent(rs.getObject("report_id", UUID.class), id -> new ArrayList<>()).add(new ReportImageResponse(
                    rs.getObject("id", UUID.class), rs.getString("content_type"), rs.getLong("size_bytes"),
                    rs.getTimestamp("created_at").toInstant(), rs.getBoolean("public_display")));
        });
        return reports.stream().map(report -> new ReportResponse(
                report.id(), report.type(), report.species(), report.sex(), report.size(), report.ageRange(), report.breed(),
                report.colors(), report.description(), report.latitude(), report.longitude(),
                report.locationAccuracyMeters(), report.locality(), report.status(), report.closureReason(),
                report.validUntil(), report.createdAt(), report.updatedAt(), report.publisherId(),
                images.getOrDefault(report.id(), List.of()))).toList();
    }

    private RowMapper<ReportResponse> reportRowMapper() {
        return (rs, row) -> {
            Array sqlColors = rs.getArray("colors");
            String[] colors = sqlColors == null ? new String[0] : (String[]) sqlColors.getArray();
            return new ReportResponse(
                    rs.getObject("id", UUID.class),
                    ReportType.valueOf(rs.getString("type")),
                    Species.valueOf(rs.getString("species")),
                    Sex.valueOf(rs.getString("sex")),
                    rs.getString("size"),
                    rs.getString("age_range"),
                    rs.getString("breed"),
                    List.of(colors),
                    rs.getString("description"),
                    rs.getObject("latitude", Double.class),
                    rs.getObject("longitude", Double.class),
                    rs.getObject("location_accuracy_meters", Double.class),
                    rs.getString("locality"),
                    ReportStatus.valueOf(rs.getString("status")),
                    rs.getString("closure_reason") == null ? null : ClosureReason.valueOf(rs.getString("closure_reason")),
                    rs.getTimestamp("valid_until").toInstant(),
                    rs.getTimestamp("created_at").toInstant(),
                    rs.getTimestamp("updated_at").toInstant(),
                    rs.getObject("publisher_id", UUID.class),
                    List.of());
        };
    }

    private void addProvenance(UUID reportId, UUID actorId, List<String> fields, String source) {
        for (String field : fields) {
            jdbc.update("""
                    INSERT INTO report_field_provenance (report_id, field_name, source, actor_id)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT (report_id, field_name) DO UPDATE
                        SET source = EXCLUDED.source, actor_id = EXCLUDED.actor_id, updated_at = now()
                    """, reportId, field, source, actorId);
        }
    }

    /**
     * Enqueues only the requested report. Callers must control publication and historical scope.
     * The same row lock used by report updates keeps the snapshot and version consistent.
     */
    @Transactional
    public Optional<UUID> enqueueSnapshot(UUID reportId) {
        return enqueueSnapshot(reportId, UUID.randomUUID());
    }

    @Transactional
    public Optional<UUID> enqueueSnapshot(UUID reportId, UUID eventId) {
        List<UUID> locked = jdbc.query("SELECT id FROM reports WHERE id = ? FOR UPDATE",
                (rs, row) -> rs.getObject("id", UUID.class), reportId);
        return locked.stream().findFirst().map(id -> {
            ReportResponse report = findById(id).orElseThrow();
            enqueue(eventId, id, "ReportSnapshot", eventPayload(report, "ReportSnapshot"));
            return eventId;
        });
    }

    private ReportResponse recordChange(UUID reportId, String eventType) {
        ReportResponse report = findById(reportId).orElseThrow();
        enqueue(UUID.randomUUID(), reportId, eventType, eventPayload(report, eventType));
        return report;
    }

    private Map<String, Object> eventPayload(ReportResponse report, String eventType) {
        Long version = jdbc.queryForObject("SELECT version FROM reports WHERE id = ?", Long.class, report.id());
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("schemaVersion", 2);
        payload.put("reportId", report.id());
        payload.put("aggregateVersion", version);
        // Deduplication must not compare this report with the post that it comes from.
        jdbc.queryForList("SELECT post_id FROM external_report WHERE report_id = ?", UUID.class, report.id())
                .forEach(post -> payload.put("origin", Map.of("kind", "EXTERNAL", "postId", post)));
        if ("ReportClosed".equals(eventType)) {
            payload.put("reason", report.closureReason().name());
            payload.put("closedAt", report.updatedAt().toString());
        }
        payload.put("report", ReportEventSnapshot.from(report));
        return payload;
    }

    private void enqueue(UUID eventId, UUID aggregateId, String eventType, Map<String, ?> payload) {
        try {
            jdbc.update("""
                    INSERT INTO outbox_event (id, aggregate_id, event_type, payload, created_at)
                    VALUES (?, ?, ?, ?::jsonb, clock_timestamp())
                    """, eventId, aggregateId, eventType, objectMapper.writeValueAsString(payload));
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException("Could not serialize the report event.", exception);
        }
    }

    private static Timestamp timestamp(Instant instant) {
        return instant == null ? null : Timestamp.from(instant);
    }

    private static String enumName(Enum<?> value) {
        return value == null ? null : value.name();
    }

    private static List<String> changedFields(UpdateReportRequest request) {
        List<String> fields = new ArrayList<>();
        if (request.size() != null) fields.add("size");
        if (request.ageRange() != null) fields.add("ageRange");
        if (request.breed() != null) fields.add("breed");
        if (request.sex() != null) fields.add("sex");
        if (request.species() != null) fields.add("species");
        if (request.colors() != null) fields.add("colors");
        if (request.description() != null) fields.add("description");
        if (request.latitude() != null) fields.add("location");
        if (request.locationAccuracyMeters() != null) fields.add("locationAccuracyMeters");
        if (Boolean.TRUE.equals(request.clearCoordinates())) {
            fields.add("location");
            fields.add("locationAccuracyMeters");
        }
        if (request.validUntil() != null) fields.add("validUntil");
        if (request.locality() != null) fields.add("locality");
        return fields;
    }

    public record ImageObject(UUID publisherId, String key, String contentType, ReportStatus status,
                              Instant validUntil, boolean publicDisplay) {}
    public record OutboxRecord(UUID id, UUID aggregateId, String eventType, String payload, Instant queuedAt, int attempts) {}
    public record FailedEventRecord(UUID id, UUID eventId, String payload, int attempts, int unavailableRetries) {}

    public enum FailureKind { MALFORMED, UNAVAILABLE, TRANSIENT, PERMANENT }
}
