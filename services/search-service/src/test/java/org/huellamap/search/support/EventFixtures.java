package org.huellamap.search.support;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.UUID;

/**
 * Loads synthetic Search-only event fixtures and builds variants for tests.
 */
public final class EventFixtures {
    private static final String ROOT = "/search-events/";
    private static final ObjectMapper MAPPER = new ObjectMapper();

    private EventFixtures() {
    }

    public static String raw(String relativePath) {
        try (var fixture = EventFixtures.class.getResourceAsStream(ROOT + relativePath)) {
            if (fixture == null) {
                throw new IOException("Missing Search test resource " + relativePath);
            }
            return new String(fixture.readAllBytes(), StandardCharsets.UTF_8);
        } catch (IOException exception) {
            throw new UncheckedIOException("Missing contract fixture " + relativePath, exception);
        }
    }

    public static ObjectNode json(String relativePath) {
        try {
            return (ObjectNode) MAPPER.readTree(raw(relativePath));
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }

    /** A schema 2 snapshot event for a new report, based on the v2 created fixture. */
    public static ObjectNode snapshot(String eventType, UUID reportId, long version) {
        ObjectNode event = json("v2/report-created.json");
        event.put("eventId", UUID.randomUUID().toString());
        event.put("aggregateId", reportId.toString());
        event.put("eventType", eventType);
        ObjectNode payload = (ObjectNode) event.get("payload");
        payload.put("aggregateVersion", version);
        payload.put("reportId", reportId.toString());
        ObjectNode report = (ObjectNode) payload.get("report");
        report.put("id", reportId.toString());
        return event;
    }

    public static ObjectNode report(ObjectNode event) {
        return (ObjectNode) event.get("payload").get("report");
    }

    public static ObjectNode closed(UUID reportId, long version) {
        ObjectNode event = json("v2/report-closed.json");
        event.put("eventId", UUID.randomUUID().toString());
        event.put("aggregateId", reportId.toString());
        ObjectNode payload = (ObjectNode) event.get("payload");
        payload.put("aggregateVersion", version);
        payload.put("reportId", reportId.toString());
        return event;
    }

    public static ObjectNode withTimestamps(ObjectNode event, Instant createdAt) {
        report(event).put("createdAt", createdAt.toString()).put("updatedAt", createdAt.toString());
        return event;
    }

    public static String text(ObjectNode node) {
        try {
            return MAPPER.writeValueAsString(node);
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }
}
