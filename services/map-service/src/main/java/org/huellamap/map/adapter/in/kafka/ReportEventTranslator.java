package org.huellamap.map.adapter.in.kafka;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.map.application.InvalidReportEventException;
import org.huellamap.map.domain.GeoPoint;
import org.huellamap.map.domain.MapReport;
import org.huellamap.map.domain.ReportEvent;
import org.huellamap.map.domain.ReportType;
import org.huellamap.map.domain.Species;

import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.Set;
import java.util.UUID;

/**
 * Anti-corruption layer between the Reports event contract (contracts/events/reports) and the map.
 *
 * <p>A tolerant reader: unknown fields and event types are accepted, so a field added later for
 * imported reports does not break the map. It never reads descriptions, breeds, colors, images,
 * publishers or actors, so they cannot reach the database by mistake.
 *
 * <p>Schema 1 events carry no location: only their closures are useful.
 */
public class ReportEventTranslator {
    public static final int CURRENT_SCHEMA = 2;
    private static final Set<String> STATE_EVENTS = Set.of("ReportCreated", "ReportUpdated", ReportEvent.SNAPSHOT);
    private static final Set<String> REMOVED_STATUSES = Set.of("CLOSED", "REMOVED");

    private final ObjectMapper objectMapper;

    public ReportEventTranslator(ObjectMapper objectMapper) {
        this.objectMapper = objectMapper;
    }

    public ReportEvent translate(String key, String message) {
        JsonNode root = parse(message);
        UUID eventId = uuid(root, "eventId");
        UUID reportId = uuid(root, "aggregateId");
        String eventType = text(root, "eventType");
        if (key != null && !key.equals(reportId.toString())) {
            throw invalid("KEY_MISMATCH", "The Kafka key does not match aggregateId.");
        }
        JsonNode payload = root.path("payload");
        if (!payload.isObject()) {
            throw invalid("MISSING_FIELD", "payload must be an object.");
        }
        if (payload.hasNonNull("reportId") && !reportId.equals(uuid(payload, "reportId"))) {
            throw invalid("INVALID_FIELD", "payload.reportId does not match aggregateId.");
        }
        int schema = schemaVersion(payload);
        if ("ReportClosed".equals(eventType)) {
            if (schema >= 2 && payload.has("report") && published(payload.path("report"), reportId)) {
                throw invalid("INVALID_SNAPSHOT", "A closure carries a published state.");
            }
            return new ReportEvent(eventId, reportId, eventType, schema < 2 ? null : version(payload),
                    new ReportEvent.Remove());
        }
        if (STATE_EVENTS.contains(eventType) && schema >= 2) {
            JsonNode report = payload.path("report");
            ReportEvent.Change change = published(report, reportId)
                    ? new ReportEvent.Publish(report(report)) : new ReportEvent.Remove();
            return new ReportEvent(eventId, reportId, eventType, version(payload), change);
        }
        return new ReportEvent(eventId, reportId, eventType, null, new ReportEvent.Ignore());
    }

    private JsonNode parse(String message) {
        if (message == null || message.isBlank()) {
            throw invalid("EMPTY_MESSAGE", "The Kafka record has no value.");
        }
        try {
            JsonNode root = objectMapper.readTree(message);
            if (root == null || !root.isObject()) {
                throw invalid("INVALID_JSON", "The event is not a JSON object.");
            }
            return root;
        } catch (JsonProcessingException exception) {
            throw invalid("INVALID_JSON", "The event is not valid JSON.");
        }
    }

    private static int schemaVersion(JsonNode payload) {
        JsonNode node = payload.get("schemaVersion");
        if (node == null || node.isNull()) {
            return 1;
        }
        if (!node.isIntegralNumber() || !node.canConvertToInt() || node.asInt() < 1) {
            throw invalid("INVALID_SCHEMA_VERSION", "schemaVersion must be a positive integer.");
        }
        if (node.asInt() > CURRENT_SCHEMA) {
            throw invalid("UNSUPPORTED_SCHEMA_VERSION",
                    "schemaVersion " + node.asInt() + " is newer than this Map release understands.");
        }
        return node.asInt();
    }

    private static long version(JsonNode payload) {
        JsonNode node = payload.get("aggregateVersion");
        if (node == null || !node.isIntegralNumber() || !node.canConvertToLong() || node.asLong() < 0) {
            throw invalid("MISSING_FIELD", "Schema 2 requires a non-negative aggregateVersion.");
        }
        return node.asLong();
    }

    private static boolean published(JsonNode report, UUID reportId) {
        if (!report.isObject()) {
            throw invalid("MISSING_FIELD", "Schema 2 report events require payload.report.");
        }
        if (!reportId.equals(uuid(report, "id"))) {
            throw invalid("INVALID_SNAPSHOT", "payload.report.id does not match aggregateId.");
        }
        String status = text(report, "status");
        if (!"PUBLISHED".equals(status) && !REMOVED_STATUSES.contains(status)) {
            throw invalid("INVALID_SNAPSHOT", "The report status has an unknown value.");
        }
        return "PUBLISHED".equals(status);
    }

    private static MapReport report(JsonNode report) {
        JsonNode locality = report.get("locality");
        return new MapReport(enumValue(ReportType.class, report, "type"), enumValue(Species.class, report, "species"),
                locality == null || !locality.isTextual() ? null : locality.asText(),
                instant(report, "createdAt"), instant(report, "validUntil"), point(report));
    }

    private static GeoPoint point(JsonNode report) {
        JsonNode latitude = report.path("latitude");
        JsonNode longitude = report.path("longitude");
        boolean noLatitude = latitude.isMissingNode() || latitude.isNull();
        boolean noLongitude = longitude.isMissingNode() || longitude.isNull();
        if (noLatitude && noLongitude) {
            return null;
        }
        if (!latitude.isNumber() || !longitude.isNumber()) {
            throw invalid("INVALID_SNAPSHOT", "latitude and longitude must be two numbers.");
        }
        try {
            return new GeoPoint(latitude.asDouble(), longitude.asDouble());
        } catch (IllegalArgumentException exception) {
            throw invalid("INVALID_SNAPSHOT", "The coordinates are out of range.");
        }
    }

    private static <E extends Enum<E>> E enumValue(Class<E> type, JsonNode node, String field) {
        try {
            return Enum.valueOf(type, text(node, field));
        } catch (IllegalArgumentException exception) {
            throw invalid("INVALID_SNAPSHOT", field + " has an unknown value.");
        }
    }

    private static UUID uuid(JsonNode node, String field) {
        try {
            return UUID.fromString(text(node, field));
        } catch (IllegalArgumentException exception) {
            throw invalid("INVALID_FIELD", field + " must be a UUID.");
        }
    }

    private static Instant instant(JsonNode node, String field) {
        try {
            return Instant.parse(text(node, field));
        } catch (DateTimeParseException exception) {
            throw invalid("INVALID_FIELD", field + " must be an ISO-8601 instant.");
        }
    }

    private static String text(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || !value.isTextual() || value.asText().isBlank()) {
            throw invalid("MISSING_FIELD", field + " is required.");
        }
        return value.asText();
    }

    private static InvalidReportEventException invalid(String code, String message) {
        return new InvalidReportEventException(code, message);
    }
}
