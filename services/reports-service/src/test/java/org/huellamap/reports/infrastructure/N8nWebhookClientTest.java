package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class N8nWebhookClientTest {
    private HttpServer server;
    private final AtomicReference<String> receivedSecret = new AtomicReference<>();
    private final AtomicReference<String> receivedIdempotencyKey = new AtomicReference<>();
    private final AtomicReference<String> receivedBody = new AtomicReference<>();

    @BeforeEach
    void startWebhook() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/webhook/huellamap-report", exchange -> {
            receivedSecret.set(exchange.getRequestHeaders().getFirst("X-HuellaMap-Webhook-Secret"));
            receivedIdempotencyKey.set(exchange.getRequestHeaders().getFirst("Idempotency-Key"));
            receivedBody.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            exchange.sendResponseHeaders(202, -1);
            exchange.close();
        });
        server.start();
    }

    @AfterEach
    void stopWebhook() {
        if (server != null) server.stop(0);
    }

    @Test
    void sendsAnAuthenticatedEventWithStableIdempotencyKey() {
        UUID eventId = UUID.randomUUID();
        ReportEventEnvelope event = new ReportEventEnvelope(
                eventId, UUID.randomUUID(), "ReportCreated", Instant.now(),
                new ObjectMapper().createObjectNode().put("type", "LOST"));
        N8nWebhookClient client = new N8nWebhookClient(
                new ObjectMapper().registerModule(new JavaTimeModule()),
                true,
                "http://127.0.0.1:" + server.getAddress().getPort() + "/webhook/huellamap-report",
                "test-secret",
                false);

        client.forward(event);

        assertEquals("test-secret", receivedSecret.get());
        assertEquals(eventId.toString(), receivedIdempotencyKey.get());
        assertTrue(receivedBody.get().contains(eventId.toString()));
    }

    @Test
    void forwardsOnlyTheAllowlistedNonSensitivePayloadFields() {
        ObjectNode payload = new ObjectMapper().createObjectNode();
        payload.put("reportId", UUID.randomUUID().toString());
        payload.put("type", "LOST");
        payload.put("species", "DOG");
        payload.put("publisherId", UUID.randomUUID().toString());
        payload.put("description", "Private description");
        payload.put("latitude", -0.180712);
        payload.put("longitude", -78.467812);
        payload.put("objectKey", "report-images/private");
        payload.put("signedUrl", "https://example.invalid/private");
        N8nWebhookClient client = new N8nWebhookClient(
                new ObjectMapper().registerModule(new JavaTimeModule()),
                true,
                "http://127.0.0.1:" + server.getAddress().getPort() + "/webhook/huellamap-report",
                "test-secret",
                false);

        client.forward(new ReportEventEnvelope(
                UUID.randomUUID(), UUID.randomUUID(), "ReportCreated", Instant.now(), payload));

        String body = receivedBody.get();
        assertTrue(body.contains("\"type\":\"LOST\""));
        assertTrue(body.contains("\"species\":\"DOG\""));
        assertFalse(body.contains("publisherId"));
        assertFalse(body.contains("Private description"));
        assertFalse(body.contains("latitude"));
        assertFalse(body.contains("longitude"));
        assertFalse(body.contains("objectKey"));
        assertFalse(body.contains("signedUrl"));
    }

    @Test
    void transformsCanonicalClosureWithoutLeakingNestedState() throws Exception {
        var mapper = new ObjectMapper().registerModule(new JavaTimeModule());
        var path = java.nio.file.Path.of("../../contracts/events/reports/v2/closed.json");
        var event = mapper.readValue(java.nio.file.Files.readString(path), ReportEventEnvelope.class);
        var client = new N8nWebhookClient(mapper, true,
                "http://127.0.0.1:" + server.getAddress().getPort() + "/webhook/huellamap-report",
                "test-secret", false);

        client.forward(event);

        assertEquals(event.eventId().toString(), receivedIdempotencyKey.get());
        var expected = java.nio.file.Path.of("../../contracts/events/reports/webhook/closed.json");
        assertEquals(mapper.readTree(java.nio.file.Files.readString(expected)), mapper.readTree(receivedBody.get()));
    }

    @Test
    void skipsSnapshotsAndUnsupportedVersionsWithoutSendingAWebhook() throws Exception {
        var mapper = new ObjectMapper().registerModule(new JavaTimeModule());
        var path = java.nio.file.Path.of("../../contracts/events/reports/v2/snapshot.json");
        var snapshot = mapper.readValue(java.nio.file.Files.readString(path), ReportEventEnvelope.class);
        var client = new N8nWebhookClient(mapper, true,
                "http://127.0.0.1:" + server.getAddress().getPort() + "/webhook/huellamap-report",
                "test-secret", false);

        client.forward(snapshot);
        client.forward(new ReportEventEnvelope(snapshot.eventId(), snapshot.aggregateId(), "ReportCreated",
                snapshot.occurredAt(), mapper.createObjectNode().put("schemaVersion", 3)));

        org.junit.jupiter.api.Assertions.assertNull(receivedBody.get());
    }

    @Test
    void rejectsNonTlsWebhookOutsideLoopbackWhenEnabled() {
        assertThrows(IllegalStateException.class, () ->
                new N8nWebhookClient(new ObjectMapper(), true, "http://n8n.example.test/webhook",
                        "test-secret", false));
    }

    @Test
    void allowsPlainHttpOnlyThroughTheExplicitInternalNetworkOptIn() {
        assertDoesNotThrow(() -> new N8nWebhookClient(
                new ObjectMapper(), true, "http://n8n:5678/webhook/huellamap-report",
                "test-secret", true));
    }

    @Test
    void disabledWebhookDoesNotRequireEndpointOrSecret() {
        N8nWebhookClient client = new N8nWebhookClient(new ObjectMapper(), false, "", "", false);
        ReportEventEnvelope event = new ReportEventEnvelope(
                UUID.randomUUID(), UUID.randomUUID(), "ReportCreated", Instant.now(),
                new ObjectMapper().createObjectNode());

        assertThrows(IllegalStateException.class, () -> client.forward(event));
    }
}
