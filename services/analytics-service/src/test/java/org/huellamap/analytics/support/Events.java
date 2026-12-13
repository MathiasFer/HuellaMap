package org.huellamap.analytics.support;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.io.InputStream;
import java.io.UncheckedIOException;
import java.time.Instant;
import java.util.UUID;

/**
 * Builds Reports event envelopes with the shape of the v1 and proposed v2 contracts. Every event
 * also carries the personal and descriptive fields Reports really sends (publisherId, actorId,
 * description, coordinates), so tests can prove Analytics never keeps them.
 */
public final class Events {
    public static final ObjectMapper JSON = new ObjectMapper();
    public static final String PUBLISHER = "0d4b7a8e-1111-4222-8333-944455566601";
    public static final String DESCRIPTION = "Perrita negra; llamar al 0999999999";

    private Events() {
    }

    /** State of a report as the v2 {@code report} object describes it. */
    public record ReportState(String type, String species, String sex, String size, String ageRange,
                              String locality, String status, Instant createdAt, Instant validUntil,
                              Instant updatedAt) {
        public ReportState with(String field, Object value) {
            return new ReportState(
                    field.equals("type") ? (String) value : type,
                    field.equals("species") ? (String) value : species,
                    field.equals("sex") ? (String) value : sex,
                    field.equals("size") ? (String) value : size,
                    field.equals("ageRange") ? (String) value : ageRange,
                    field.equals("locality") ? (String) value : locality,
                    field.equals("status") ? (String) value : status,
                    field.equals("createdAt") ? (Instant) value : createdAt,
                    field.equals("validUntil") ? (Instant) value : validUntil,
                    field.equals("updatedAt") ? (Instant) value : updatedAt);
        }
    }

    public static ObjectNode envelope(UUID eventId, UUID reportId, String eventType) {
        ObjectNode root = JSON.createObjectNode();
        root.put("eventId", eventId.toString());
        root.put("aggregateId", reportId.toString());
        root.put("eventType", eventType);
        // Publication time, deliberately far from the business times to prove it is not used.
        root.put("occurredAt", "2030-01-01T00:00:00Z");
        return root;
    }

    public static FixtureEvent v1Created(UUID eventId, UUID reportId, String type, String species, Instant createdAt) {
        ObjectNode root = envelope(eventId, reportId, "ReportCreated");
        root.putObject("payload").put("reportId", reportId.toString()).put("publisherId", PUBLISHER)
                .put("type", type).put("species", species).put("createdAt", createdAt.toString());
        return event(root);
    }

    public static FixtureEvent v1Updated(UUID eventId, UUID reportId) {
        ObjectNode root = envelope(eventId, reportId, "ReportUpdated");
        root.putObject("payload").put("reportId", reportId.toString()).put("actorId", PUBLISHER);
        return event(root);
    }

    public static FixtureEvent v1Closed(UUID eventId, UUID reportId, String reason) {
        ObjectNode root = envelope(eventId, reportId, "ReportClosed");
        root.putObject("payload").put("reportId", reportId.toString()).put("actorId", PUBLISHER).put("reason", reason);
        return event(root);
    }

    public static FixtureEvent v2Report(UUID eventId, String eventType, UUID reportId, long version, ReportState state) {
        ObjectNode root = envelope(eventId, reportId, eventType);
        ObjectNode payload = root.putObject("payload");
        payload.put("schemaVersion", 2).put("aggregateVersion", version).put("reportId", reportId.toString())
                .put("publisherId", PUBLISHER).put("type", state.type()).put("species", state.species());
        ObjectNode report = payload.putObject("report");
        report.put("id", reportId.toString()).put("type", state.type()).put("species", state.species())
                .put("sex", state.sex()).put("size", state.size()).put("ageRange", state.ageRange())
                .put("breed", "Mestizo").put("description", DESCRIPTION)
                .put("latitude", -0.181).put("longitude", -78.485)
                .put("status", state.status()).put("validUntil", state.validUntil().toString())
                .put("createdAt", state.createdAt().toString()).put("updatedAt", state.updatedAt().toString());
        if (state.locality() != null) {
            report.put("locality", state.locality());
        }
        report.putArray("colors").add("Negro");
        report.putArray("images").addObject().put("id", UUID.randomUUID().toString()).put("contentType", "image/jpeg");
        return event(root);
    }

    public static FixtureEvent v2Closed(UUID eventId, UUID reportId, long version, String reason) {
        ObjectNode root = envelope(eventId, reportId, "ReportClosed");
        root.putObject("payload").put("schemaVersion", 2).put("aggregateVersion", version)
                .put("reportId", reportId.toString()).put("actorId", PUBLISHER).put("reason", reason);
        return event(root);
    }

    public static FixtureEvent raw(UUID key, String json) {
        return new FixtureEvent(key == null ? null : key.toString(), json);
    }

    public static ObjectNode contract(String path) {
        try (InputStream stream = Events.class.getResourceAsStream("/contracts/reports/" + path)) {
            return (ObjectNode) JSON.readTree(stream);
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }

    public static FixtureEvent event(ObjectNode root) {
        try {
            return new FixtureEvent(root.get("aggregateId").asText(), JSON.writeValueAsString(root));
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }
}
