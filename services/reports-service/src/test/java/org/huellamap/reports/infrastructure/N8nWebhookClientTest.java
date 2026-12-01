package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.databind.ObjectMapper;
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

import static org.junit.jupiter.api.Assertions.assertEquals;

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
                "test-secret");

        client.forward(event);

        assertEquals("test-secret", receivedSecret.get());
        assertEquals(eventId.toString(), receivedIdempotencyKey.get());
        org.junit.jupiter.api.Assertions.assertTrue(receivedBody.get().contains(eventId.toString()));
    }

    @Test
    void rejectsNonTlsWebhookOutsideLoopbackWhenEnabled() {
        org.junit.jupiter.api.Assertions.assertThrows(IllegalStateException.class, () ->
                new N8nWebhookClient(new ObjectMapper(), true, "http://n8n.example.test/webhook", "test-secret"));
    }

    @Test
    void disabledWebhookDoesNotRequireEndpointOrSecret() {
        N8nWebhookClient client = new N8nWebhookClient(new ObjectMapper(), false, "", "");
        ReportEventEnvelope event = new ReportEventEnvelope(
                UUID.randomUUID(), UUID.randomUUID(), "ReportCreated", Instant.now(),
                new ObjectMapper().createObjectNode());

        org.junit.jupiter.api.Assertions.assertThrows(IllegalStateException.class, () -> client.forward(event));
    }
}
