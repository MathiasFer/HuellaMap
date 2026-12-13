package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import com.sun.net.httpserver.HttpServer;
import org.huellamap.reports.infrastructure.N8nDeliveryException.Kind;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Base64;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class N8nWebhookClientTest {
    private static final String SECRET = "unit-test-only-signing-secret-0123456789";
    private static final Instant NOW = Instant.parse("2026-12-12T10:00:00Z");
    private final ObjectMapper mapper = new ObjectMapper().registerModule(new JavaTimeModule());
    private HttpServer server;
    private final AtomicReference<String> authorization = new AtomicReference<>();
    private final AtomicReference<String> legacySecretHeader = new AtomicReference<>();
    private final AtomicReference<String> idempotencyKey = new AtomicReference<>();
    private final AtomicReference<String> receivedBody = new AtomicReference<>();
    private final AtomicInteger responseStatus = new AtomicInteger(202);
    private final AtomicReference<String> responseOverride = new AtomicReference<>();

    @BeforeEach
    void startWebhook() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/webhook/huellamap-report", exchange -> {
            authorization.set(exchange.getRequestHeaders().getFirst("Authorization"));
            legacySecretHeader.set(exchange.getRequestHeaders().getFirst("X-HuellaMap-Webhook-Secret"));
            idempotencyKey.set(exchange.getRequestHeaders().getFirst("Idempotency-Key"));
            String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            receivedBody.set(body);
            String response = responseOverride.get() != null ? responseOverride.get()
                    : "{\"accepted\":true,\"eventId\":\"" + mapper.readTree(body).path("eventId").asText() + "\"}";
            byte[] bytes = response.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(responseStatus.get(), bytes.length);
            exchange.getResponseBody().write(bytes);
            exchange.close();
        });
        server.start();
    }

    @AfterEach
    void stopWebhook() {
        if (server != null) server.stop(0);
    }

    @Test
    void signsAShortLivedTokenBoundToTheEventAndTheExactBody() throws Exception {
        UUID eventId = UUID.randomUUID();
        client().forward(new ReportEventEnvelope(eventId, UUID.randomUUID(), "ReportCreated", NOW,
                mapper.createObjectNode().put("type", "LOST")));

        String[] token = authorization.get().substring("Bearer ".length()).split("\\.");
        assertEquals(3, token.length);
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(SECRET.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
        String expectedSignature = Base64.getUrlEncoder().withoutPadding().encodeToString(
                mac.doFinal((token[0] + "." + token[1]).getBytes(StandardCharsets.US_ASCII)));
        assertEquals(expectedSignature, token[2]);
        JsonNode header = mapper.readTree(Base64.getUrlDecoder().decode(token[0]));
        assertEquals("HS256", header.path("alg").asText());
        JsonNode claims = mapper.readTree(Base64.getUrlDecoder().decode(token[1]));
        assertEquals("huellamap-reports", claims.path("iss").asText());
        assertEquals("huellamap-n8n", claims.path("aud").asText());
        assertEquals(NOW.getEpochSecond(), claims.path("iat").asLong());
        assertEquals(NOW.getEpochSecond() + 300, claims.path("exp").asLong());
        assertEquals(eventId.toString(), claims.path("eventId").asText());
        String bodyHash = Base64.getUrlEncoder().withoutPadding().encodeToString(MessageDigest.getInstance("SHA-256")
                .digest(receivedBody.get().getBytes(StandardCharsets.UTF_8)));
        assertEquals(bodyHash, claims.path("bodySha256").asText());
        assertEquals(eventId.toString(), idempotencyKey.get());
        assertNull(legacySecretHeader.get(), "The raw shared secret must never travel in a header.");
        assertFalse(authorization.get().contains(SECRET));
    }

    @Test
    void forwardsOnlyTheAllowlistedNonSensitivePayloadFieldsAndDeclaresHistoricalV1() throws Exception {
        ObjectNode payload = mapper.createObjectNode();
        payload.put("reportId", UUID.randomUUID().toString());
        payload.put("type", "LOST");
        payload.put("species", "DOG");
        payload.put("publisherId", UUID.randomUUID().toString());
        payload.put("description", "Private description");
        payload.put("latitude", -0.180712);
        payload.put("longitude", -78.467812);
        payload.put("objectKey", "report-images/private");
        payload.put("signedUrl", "https://example.invalid/private");

        client().forward(new ReportEventEnvelope(UUID.randomUUID(), UUID.randomUUID(), "ReportCreated", NOW, payload));

        String body = receivedBody.get();
        assertTrue(body.contains("\"type\":\"LOST\""));
        assertTrue(body.contains("\"species\":\"DOG\""));
        assertEquals(1, mapper.readTree(body).path("payload").path("schemaVersion").asInt());
        for (String leaked : new String[]{"publisherId", "Private description", "latitude", "longitude",
                "objectKey", "signedUrl"}) {
            assertFalse(body.contains(leaked), leaked);
        }
    }

    @Test
    void transformsCanonicalClosureIntoTheVersionedWebhookContract() throws Exception {
        var event = mapper.readValue(Files.readString(Path.of("../../contracts/events/reports/v2/closed.json")),
                ReportEventEnvelope.class);

        client().forward(event);

        assertEquals(event.eventId().toString(), idempotencyKey.get());
        var expected = Path.of("../../contracts/events/reports/webhook/closed.json");
        assertEquals(mapper.readTree(Files.readString(expected)), mapper.readTree(receivedBody.get()));
    }

    @Test
    void skipsSnapshotsWithoutSendingAWebhook() throws Exception {
        var snapshot = mapper.readValue(Files.readString(Path.of("../../contracts/events/reports/v2/snapshot.json")),
                ReportEventEnvelope.class);

        client().forward(snapshot);

        assertNull(receivedBody.get());
    }

    @Test
    void rejectsUnsupportedSchemaVersionsAsPermanentWithoutSendingAWebhook() {
        N8nDeliveryException failure = assertThrows(N8nDeliveryException.class, () -> client().forward(
                new ReportEventEnvelope(UUID.randomUUID(), UUID.randomUUID(), "ReportCreated", NOW,
                        mapper.createObjectNode().put("schemaVersion", 3))));

        assertEquals(Kind.PERMANENT, failure.kind());
        assertNull(receivedBody.get());
    }

    @ParameterizedTest
    @CsvSource({"500,TRANSIENT", "503,UNAVAILABLE", "429,TRANSIENT", "404,UNAVAILABLE", "409,UNAVAILABLE",
            "502,UNAVAILABLE", "400,PERMANENT", "401,PERMANENT", "403,PERMANENT", "422,PERMANENT"})
    void classifiesHttpFailures(int status, Kind kind) {
        responseStatus.set(status);
        responseOverride.set("{\"accepted\":false,\"error\":\"unsupported_schema_version\"}");

        N8nDeliveryException failure = assertThrows(N8nDeliveryException.class, () -> client().forward(event()));

        assertEquals(kind, failure.kind());
        assertEquals(status, failure.status());
        // HttpURLConnection does not expose the body of a 401 response.
        if (status != 401) assertTrue(failure.getMessage().contains("(unsupported_schema_version)"));
    }

    @Test
    void treatsARefusedConnectionAsUnavailable() throws Exception {
        int closedPort;
        try (ServerSocket socket = new ServerSocket(0)) {
            closedPort = socket.getLocalPort();
        }
        N8nWebhookClient client = new N8nWebhookClient(mapper, true,
                "http://127.0.0.1:" + closedPort + "/webhook/huellamap-report", SECRET, false,
                Clock.fixed(NOW, ZoneOffset.UTC));

        assertEquals(Kind.UNAVAILABLE, assertThrows(N8nDeliveryException.class, () -> client.forward(event())).kind());
    }

    @Test
    void aSuccessStatusWithoutDurableConfirmationIsAFailedAttempt() {
        responseStatus.set(200);
        responseOverride.set("{\"message\":\"Workflow was started\"}");
        assertEquals(Kind.TRANSIENT, assertThrows(N8nDeliveryException.class, () -> client().forward(event())).kind());

        // What n8n returns when the workflow fails before its response node.
        responseOverride.set("");
        assertEquals(Kind.TRANSIENT, assertThrows(N8nDeliveryException.class, () -> client().forward(event())).kind());
    }

    @Test
    void rejectsShortSecretsWhenEnabled() {
        assertThrows(IllegalStateException.class, () -> new N8nWebhookClient(mapper, true,
                "http://127.0.0.1:1/webhook", "short-secret", false));
    }

    @Test
    void rejectsNonTlsWebhookOutsideLoopbackWhenEnabled() {
        assertThrows(IllegalStateException.class, () ->
                new N8nWebhookClient(mapper, true, "http://n8n.example.test/webhook", SECRET, false));
    }

    @Test
    void allowsPlainHttpOnlyThroughTheExplicitInternalNetworkOptIn() {
        assertDoesNotThrow(() -> new N8nWebhookClient(
                mapper, true, "http://n8n:5678/webhook/huellamap-report", SECRET, true));
    }

    @Test
    void disabledWebhookDoesNotRequireEndpointOrSecret() {
        N8nWebhookClient client = new N8nWebhookClient(mapper, false, "", "", false);

        assertThrows(IllegalStateException.class, () -> client.forward(event()));
    }

    private N8nWebhookClient client() {
        return new N8nWebhookClient(mapper, true,
                "http://127.0.0.1:" + server.getAddress().getPort() + "/webhook/huellamap-report", SECRET, false,
                Clock.fixed(NOW, ZoneOffset.UTC));
    }

    private ReportEventEnvelope event() {
        return new ReportEventEnvelope(UUID.randomUUID(), UUID.randomUUID(), "ReportCreated", NOW,
                mapper.createObjectNode().put("type", "LOST"));
    }
}
