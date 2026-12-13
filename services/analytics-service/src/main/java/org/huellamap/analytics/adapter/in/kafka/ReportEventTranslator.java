package org.huellamap.analytics.adapter.in.kafka;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.analytics.application.InvalidReportEventException;
import org.huellamap.analytics.domain.AgeCategory;
import org.huellamap.analytics.domain.ClosureReason;
import org.huellamap.analytics.domain.DataLevel;
import org.huellamap.analytics.domain.Lifecycle;
import org.huellamap.analytics.domain.ReportAttributes;
import org.huellamap.analytics.domain.ReportEvent;
import org.huellamap.analytics.domain.ReportStatus;
import org.huellamap.analytics.domain.ReportType;
import org.huellamap.analytics.domain.Sex;
import org.huellamap.analytics.domain.SizeCategory;
import org.huellamap.analytics.domain.Species;

import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.Set;
import java.util.UUID;

/**
 * Anti-corruption layer between the Reports event contract and the Analytics domain. It is a
 * tolerant reader: unknown fields and event types are accepted; a broken message raises
 * {@link InvalidReportEventException} with a stable reason code that never quotes its content.
 *
 * <p>It reads only what indicators need. In particular it never reads {@code publisherId},
 * {@code actorId}, descriptions, breeds, colors, coordinates or images, so they cannot reach the
 * database by mistake.
 *
 * <p>Schema 1 (what Reports emits today):
 * <ul>
 *   <li>ReportCreated: type, species and {@code createdAt}; status PUBLISHED is implied.</li>
 *   <li>ReportUpdated: carries no data, so it is skipped.</li>
 *   <li>ReportClosed: reason, without closure time.</li>
 * </ul>
 * Schema 2 carries versioned report state and explicit business closure time.
 */
public class ReportEventTranslator {
    public static final int CURRENT_SCHEMA = 2;
    static final Set<String> REPORT_EVENTS = Set.of("ReportCreated", "ReportUpdated", "ReportSnapshot");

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
            throw new InvalidReportEventException("KEY_MISMATCH", "The Kafka key does not match aggregateId.");
        }
        JsonNode payload = root.path("payload");
        if (!payload.isObject()) {
            throw new InvalidReportEventException("MISSING_FIELD", "payload must be an object.");
        }
        JsonNode payloadReportId = payload.get("reportId");
        if (payloadReportId != null && !payloadReportId.isNull()
                && !reportId.toString().equals(payloadReportId.asText())) {
            throw new InvalidReportEventException("INVALID_FIELD", "payload.reportId does not match aggregateId.");
        }
        int schema = schemaVersion(payload);

        if (REPORT_EVENTS.contains(eventType)) {
            if (schema >= 2) {
                JsonNode report = payload.path("report");
                return new ReportEvent(eventId, reportId, eventType, schema, aggregateVersion(payload),
                        fullAttributes(report, reportId), lifecycle(report));
            }
            if ("ReportCreated".equals(eventType)) {
                ReportAttributes attributes = ReportAttributes.minimal(
                        enumValue(ReportType.class, payload, "type"),
                        enumValue(Species.class, payload, "species"),
                        instant(payload, "createdAt"));
                return new ReportEvent(eventId, reportId, eventType, schema, null, attributes, Lifecycle.published());
            }
            return new ReportEvent(eventId, reportId, eventType, schema, null, null, null);
        }
        if ("ReportClosed".equals(eventType)) {
            Lifecycle closed = Lifecycle.closedFor(enumValue(ClosureReason.class, payload, "reason"));
            if (schema == 1) {
                return new ReportEvent(eventId, reportId, eventType, schema, null, null, closed);
            }
            JsonNode report = payload.path("report");
            Instant closedAt = optionalInstant(payload, "closedAt");
            if (report.isMissingNode() && closedAt == null) {
                // Compatibility with the pre-contract proposal used in local integrations.
                return new ReportEvent(eventId, reportId, eventType, schema, aggregateVersion(payload), null, closed);
            }
            Lifecycle state = lifecycle(report);
            Lifecycle expected = new Lifecycle(closed.status(), closed.reason(), instant(payload, "closedAt"));
            if (!expected.equals(state)) {
                throw new InvalidReportEventException("INVALID_FIELD", "Closure fields disagree with report state.");
            }
            return new ReportEvent(eventId, reportId, eventType, schema, aggregateVersion(payload),
                    fullAttributes(report, reportId), state);
        }
        // Unknown event types are tolerated and recorded as skipped.
        return new ReportEvent(eventId, reportId, eventType, schema, null, null, null);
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
            throw new InvalidReportEventException("INVALID_JSON", "The event is not valid JSON.");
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
            // Quarantined, not skipped: once Analytics learns the schema the event can be repaired.
            throw new InvalidReportEventException("UNSUPPORTED_SCHEMA_VERSION",
                    "schemaVersion " + node.asInt() + " is newer than this Analytics release understands.");
        }
        return node.asInt();
    }

    private static long aggregateVersion(JsonNode payload) {
        JsonNode node = payload.get("aggregateVersion");
        if (node == null || !node.isIntegralNumber() || !node.canConvertToLong() || node.asLong() < 0) {
            throw new InvalidReportEventException("MISSING_FIELD", "Schema 2 requires a non-negative aggregateVersion.");
        }
        return node.asLong();
    }

    private static ReportAttributes fullAttributes(JsonNode report, UUID reportId) {
        if (!report.isObject()) {
            throw new InvalidReportEventException("MISSING_FIELD", "Schema 2 report events require payload.report.");
        }
        if (!reportId.equals(uuid(report, "id"))) {
            throw new InvalidReportEventException("INVALID_FIELD", "payload.report.id does not match aggregateId.");
        }
        try {
            return new ReportAttributes(
                    enumValue(ReportType.class, report, "type"),
                    enumValue(Species.class, report, "species"),
                    optionalEnum(Sex.class, report, "sex"),
                    SizeCategory.fromText(optionalText(report, "size")),
                    AgeCategory.fromText(optionalText(report, "ageRange")),
                    optionalText(report, "locality"),
                    instant(report, "createdAt"),
                    instant(report, "validUntil"),
                    DataLevel.FULL);
        } catch (IllegalArgumentException exception) {
            throw new InvalidReportEventException("INVALID_FIELD", "payload.report has an invalid value.");
        }
    }

    private static Lifecycle lifecycle(JsonNode report) {
        ReportStatus status = enumValue(ReportStatus.class, report, "status");
        if (status == ReportStatus.PUBLISHED) {
            if (report.has("closedAt") || report.has("closureReason")) {
                throw new InvalidReportEventException("INVALID_FIELD", "Published state cannot have closure fields.");
            }
            return Lifecycle.published();
        }
        if (!report.has("closedAt") && !report.has("closureReason")) {
            // Older proposal snapshots only carried updatedAt for terminal reports.
            return new Lifecycle(status, status == ReportStatus.REMOVED ? ClosureReason.REMOVED : null,
                    optionalInstant(report, "updatedAt"));
        }
        ClosureReason reason = enumValue(ClosureReason.class, report, "closureReason");
        if (Lifecycle.closedFor(reason).status() != status) {
            throw new InvalidReportEventException("INVALID_FIELD", "Closure reason disagrees with report status.");
        }
        return new Lifecycle(status, reason, instant(report, "closedAt"));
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
        return value == null || !value.isTextual() ? null : value.asText();
    }

    private static <E extends Enum<E>> E enumValue(Class<E> type, JsonNode node, String field) {
        String value = text(node, field);
        try {
            return Enum.valueOf(type, value);
        } catch (IllegalArgumentException exception) {
            throw new InvalidReportEventException("INVALID_FIELD", field + " has an unknown value.");
        }
    }

    private static <E extends Enum<E>> E optionalEnum(Class<E> type, JsonNode node, String field) {
        return optionalText(node, field) == null ? null : enumValue(type, node, field);
    }

    private static Instant instant(JsonNode node, String field) {
        Instant value = optionalInstant(node, field);
        if (value == null) {
            throw new InvalidReportEventException("MISSING_FIELD", field + " is required.");
        }
        return value;
    }

    private static Instant optionalInstant(JsonNode node, String field) {
        String value = optionalText(node, field);
        if (value == null) {
            return null;
        }
        try {
            return Instant.parse(value);
        } catch (DateTimeParseException exception) {
            throw new InvalidReportEventException("INVALID_FIELD", field + " must be an ISO-8601 instant.");
        }
    }
}
