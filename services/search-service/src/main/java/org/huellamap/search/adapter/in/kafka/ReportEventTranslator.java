package org.huellamap.search.adapter.in.kafka;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.search.application.InvalidReportEventException;
import org.huellamap.search.domain.GeoLocation;
import org.huellamap.search.domain.ReportChange;
import org.huellamap.search.domain.ReportDocument;
import org.huellamap.search.domain.ReportEvent;
import org.huellamap.search.domain.ReportStatus;
import org.huellamap.search.domain.ReportType;
import org.huellamap.search.domain.Sex;
import org.huellamap.search.domain.Species;

import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.UUID;

/**
 * Anti-corruption layer between the Reports event contract and the Search domain.
 *
 * <p>It is a tolerant reader: unknown fields and unknown event types are accepted (the latter
 * become {@link ReportChange.Skip}), while structurally broken messages raise
 * {@link InvalidReportEventException} with a stable reason code.
 *
 * <p>Historical payload schema 1 carries no report state and no aggregate
 * version, so created/updated events cannot populate the index; only closure is usable.
 * Payload schema 2 is the canonical contract in contracts/events/reports.
 */
public class ReportEventTranslator {
    public static final int CURRENT_SCHEMA = 2;
    static final Set<String> SNAPSHOT_EVENTS = Set.of("ReportCreated", "ReportUpdated", "ReportSnapshot");
    static final String CLOSED_EVENT = "ReportClosed";

    private final ObjectMapper objectMapper;

    public ReportEventTranslator(ObjectMapper objectMapper) {
        this.objectMapper = objectMapper;
    }

    public ReportEvent translate(String key, String message) {
        JsonNode root = parse(message);
        UUID eventId = uuid(root, "eventId");
        UUID aggregateId = uuid(root, "aggregateId");
        String eventType = text(root, "eventType");
        Instant occurredAt = optionalInstant(root, "occurredAt");
        if (key != null && !key.equals(aggregateId.toString())) {
            throw new InvalidReportEventException("KEY_MISMATCH", "The Kafka key does not match aggregateId.");
        }
        JsonNode payload = root.path("payload");
        if (!payload.isObject()) {
            throw new InvalidReportEventException("MISSING_FIELD", "payload must be an object.");
        }
        int schema = schemaVersion(payload);
        if (schema == 2 && payload.has("reportId") && !aggregateId.equals(uuid(payload, "reportId"))) {
            throw new InvalidReportEventException("INVALID_FIELD", "payload.reportId does not match aggregateId.");
        }

        if (SNAPSHOT_EVENTS.contains(eventType)) {
            if (schema < 2) {
                return new ReportEvent(eventId, eventType, null, occurredAt, new ReportChange.Skip(aggregateId,
                        "Payload schema 1 has no searchable report state; Reports must emit schema 2."));
            }
            long version = aggregateVersion(payload);
            JsonNode report = payload.path("report");
            ReportChange change = snapshotStatus(report, aggregateId) == ReportStatus.PUBLISHED
                    ? new ReportChange.Upsert(document(report, aggregateId))
                    : new ReportChange.Remove(aggregateId);
            return new ReportEvent(eventId, eventType, version, occurredAt, change);
        }
        if (CLOSED_EVENT.equals(eventType)) {
            if (schema == 2 && payload.has("report")) {
                ReportStatus status = snapshotStatus(payload.path("report"), aggregateId);
                Instant closedAt = instant(payload, "closedAt");
                String reason = text(payload, "reason");
                if (status == ReportStatus.PUBLISHED
                        || !closedAt.equals(instant(payload.path("report"), "closedAt"))
                        || !reason.equals(text(payload.path("report"), "closureReason"))) {
                    throw new InvalidReportEventException("INVALID_SNAPSHOT", "Closure fields disagree with report state.");
                }
            }
            Long version = schema < 2 ? null : aggregateVersion(payload);
            return new ReportEvent(eventId, eventType, version, occurredAt, new ReportChange.Remove(aggregateId));
        }
        return new ReportEvent(eventId, eventType, null, occurredAt,
                new ReportChange.Skip(aggregateId, "Event type " + eventType + " is not used by Search."));
    }

    private JsonNode parse(String message) {
        if (message == null || message.isBlank()) {
            throw new InvalidReportEventException("EMPTY_MESSAGE", "The Kafka record has no value.");
        }
        try {
            JsonNode root = objectMapper.readTree(message);
            if (root == null || !root.isObject()) {
                throw new InvalidReportEventException("INVALID_JSON", "The event is not a JSON object.");
            }
            return root;
        } catch (JsonProcessingException exception) {
            throw new InvalidReportEventException("INVALID_JSON", "The event is not valid JSON.", exception);
        }
    }

    private static int schemaVersion(JsonNode payload) {
        JsonNode node = payload.get("schemaVersion");
        if (node == null || node.isNull()) {
            return 1;
        }
        // isIntegralNumber rejects 2.5 and 2.0; canConvertToInt rejects values beyond int.
        if (!node.isIntegralNumber() || !node.canConvertToInt() || node.asInt() < 1) {
            throw new InvalidReportEventException("INVALID_SCHEMA_VERSION", "schemaVersion must be a positive integer.");
        }
        if (node.asInt() > CURRENT_SCHEMA) {
            // Parked rather than skipped: after Search learns the new schema the event can be replayed.
            throw new InvalidReportEventException("UNSUPPORTED_SCHEMA_VERSION",
                    "schemaVersion " + node.asInt() + " is newer than this Search release understands.");
        }
        return node.asInt();
    }

    private static long aggregateVersion(JsonNode payload) {
        JsonNode node = payload.get("aggregateVersion");
        if (node == null || !node.canConvertToLong() || !node.isIntegralNumber() || node.asLong() < 0) {
            throw new InvalidReportEventException("MISSING_FIELD", "Schema 2 requires a non-negative aggregateVersion.");
        }
        return node.asLong();
    }

    private static ReportStatus snapshotStatus(JsonNode report, UUID aggregateId) {
        if (!report.isObject()) {
            throw new InvalidReportEventException("MISSING_FIELD", "Schema 2 snapshot events require payload.report.");
        }
        if (!uuid(report, "id").equals(aggregateId)) {
            throw new InvalidReportEventException("INVALID_SNAPSHOT", "payload.report.id does not match aggregateId.");
        }
        try {
            return enumValue(ReportStatus.class, report, "status");
        } catch (IllegalArgumentException exception) {
            throw new InvalidReportEventException("INVALID_SNAPSHOT", "Report status has an unknown value.", exception);
        }
    }

    private static ReportDocument document(JsonNode report, UUID aggregateId) {
        try {
            return new ReportDocument(
                    aggregateId,
                    enumValue(ReportType.class, report, "type"),
                    enumValue(Species.class, report, "species"),
                    enumValue(Sex.class, report, "sex"),
                    optionalText(report, "size"),
                    optionalText(report, "ageRange"),
                    optionalText(report, "breed"),
                    colors(report),
                    optionalText(report, "description"),
                    location(report),
                    optionalText(report, "locality"),
                    enumValue(ReportStatus.class, report, "status"),
                    instant(report, "validUntil"),
                    instant(report, "createdAt"),
                    instant(report, "updatedAt"),
                    images(report));
        } catch (IllegalArgumentException | NullPointerException exception) {
            // Domain invariants (lengths, colors, coordinates) rejected the snapshot.
            throw new InvalidReportEventException("INVALID_SNAPSHOT", exception.getMessage(), exception);
        }
    }

    private static GeoLocation location(JsonNode report) {
        JsonNode latitude = report.get("latitude");
        JsonNode longitude = report.get("longitude");
        boolean hasLatitude = latitude != null && !latitude.isNull();
        boolean hasLongitude = longitude != null && !longitude.isNull();
        if (hasLatitude != hasLongitude) {
            throw new IllegalArgumentException("latitude and longitude must be provided together.");
        }
        if (!hasLatitude) {
            return null;
        }
        if (!latitude.isNumber() || !longitude.isNumber()) {
            throw new IllegalArgumentException("Coordinates must be numbers.");
        }
        return new GeoLocation(latitude.asDouble(), longitude.asDouble());
    }

    private static List<String> colors(JsonNode report) {
        JsonNode node = report.get("colors");
        if (node == null || !node.isArray()) {
            throw new IllegalArgumentException("colors must be an array.");
        }
        List<String> colors = new ArrayList<>();
        node.forEach(color -> {
            if (!color.isTextual()) {
                throw new IllegalArgumentException("colors must contain text.");
            }
            colors.add(color.asText());
        });
        return colors;
    }

    private static List<ReportDocument.PublicImage> images(JsonNode report) {
        JsonNode node = report.get("images");
        if (node == null || node.isNull()) {
            return List.of();
        }
        if (!node.isArray()) {
            throw new IllegalArgumentException("images must be an array.");
        }
        List<ReportDocument.PublicImage> images = new ArrayList<>();
        for (JsonNode image : node) {
            JsonNode publicDisplay = image.get("publicDisplay");
            if (publicDisplay == null || !publicDisplay.isBoolean() || !publicDisplay.booleanValue()) {
                // Only an explicit JSON true publishes an image: missing, null, "true" or 1 do not.
                continue;
            }
            images.add(new ReportDocument.PublicImage(uuid(image, "id"), text(image, "contentType")));
        }
        return images;
    }

    private static <E extends Enum<E>> E enumValue(Class<E> type, JsonNode node, String field) {
        String value = text(node, field);
        try {
            return Enum.valueOf(type, value);
        } catch (IllegalArgumentException exception) {
            throw new IllegalArgumentException(field + " has an unknown value.");
        }
    }

    private static UUID uuid(JsonNode node, String field) {
        String value = text(node, field);
        try {
            return UUID.fromString(value);
        } catch (IllegalArgumentException exception) {
            throw new InvalidReportEventException("INVALID_FIELD", field + " must be a UUID.");
        }
    }

    private static String text(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || !value.isTextual() || value.asText().isBlank()) {
            throw new InvalidReportEventException("MISSING_FIELD", field + " is required.");
        }
        return value.asText();
    }

    private static String optionalText(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || value.isNull()) {
            return null;
        }
        if (!value.isTextual()) {
            throw new IllegalArgumentException(field + " must be text.");
        }
        return value.asText();
    }

    private static Instant instant(JsonNode node, String field) {
        Instant value = optionalInstant(node, field);
        if (value == null) {
            throw new InvalidReportEventException("MISSING_FIELD", field + " is required.");
        }
        return value;
    }

    private static Instant optionalInstant(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || value.isNull()) {
            return null;
        }
        try {
            return Instant.parse(value.asText());
        } catch (DateTimeParseException exception) {
            throw new InvalidReportEventException("INVALID_FIELD", field + " must be an ISO-8601 instant.");
        }
    }
}
