package org.huellamap.map.support;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.json.JsonMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.io.InputStream;
import java.io.UncheckedIOException;
import java.time.Instant;
import java.util.UUID;

/** Synthetic Reports events shaped like contracts/events/reports. */
public final class Events {
    public static final ObjectMapper JSON = JsonMapper.builder().findAndAddModules().build();
    public static final String DESCRIPTION = "Perrita negra; llamar al 0999999999";
    public static final Instant FAR = Instant.parse("2099-01-01T00:00:00Z");

    private Events() {
    }

    /** A published report; {@code json} may be changed before sending it. */
    public static ObjectNode state(UUID id, long version, String eventType, double latitude, double longitude) {
        ObjectNode root = envelope(id, eventType);
        ObjectNode payload = root.putObject("payload").put("schemaVersion", 2).put("aggregateVersion", version)
                .put("reportId", id.toString()).put("publisherId", "8f14e45f-ceea-467f-a0e6-1f2d3c4b5a69");
        ObjectNode report = payload.putObject("report");
        report.put("id", id.toString()).put("type", "LOST").put("species", "DOG").put("sex", "FEMALE")
                .put("description", DESCRIPTION).put("latitude", latitude).put("longitude", longitude)
                .put("locality", "Quito").put("status", "PUBLISHED").put("validUntil", FAR.toString())
                .put("createdAt", "2026-12-10T15:00:00Z").put("updatedAt", "2026-12-10T15:00:00Z");
        report.putArray("colors").add("Negro");
        report.putArray("images");
        return root;
    }

    public static ObjectNode created(UUID id, double latitude, double longitude) {
        return state(id, 0, "ReportCreated", latitude, longitude);
    }

    public static ObjectNode report(ObjectNode event) {
        return (ObjectNode) event.path("payload").path("report");
    }

    public static ObjectNode closed(UUID id, long version, String status, String reason) {
        ObjectNode root = envelope(id, "ReportClosed");
        ObjectNode payload = root.putObject("payload").put("schemaVersion", 2).put("aggregateVersion", version)
                .put("reportId", id.toString()).put("reason", reason).put("closedAt", "2026-12-20T15:00:00Z");
        payload.putObject("report").put("id", id.toString()).put("status", status)
                .put("closedAt", "2026-12-20T15:00:00Z").put("closureReason", reason);
        return root;
    }

    public static ObjectNode closedV1(UUID id) {
        ObjectNode root = envelope(id, "ReportClosed");
        root.putObject("payload").put("reportId", id.toString()).put("reason", "REUNITED");
        return root;
    }

    public static ObjectNode contract(String path) {
        try (InputStream stream = Events.class.getResourceAsStream("/contracts/reports/" + path)) {
            return (ObjectNode) JSON.readTree(stream);
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }

    public static FixtureEvent event(ObjectNode root) {
        return new FixtureEvent(root.get("aggregateId").asText(), root.toString());
    }

    private static ObjectNode envelope(UUID id, String eventType) {
        return JSON.createObjectNode().put("eventId", UUID.randomUUID().toString()).put("aggregateId", id.toString())
                .put("eventType", eventType).put("occurredAt", "2030-01-01T00:00:00Z");
    }
}
