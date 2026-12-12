package org.huellamap.reports;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.application.port.ImageAnalysisProvider;
import org.huellamap.reports.application.port.ObjectStorage;
import org.huellamap.reports.application.port.ReportBackfill;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.kafka.KafkaContainer;

import java.io.IOException;
import java.net.ServerSocket;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * HM-43 opt-in end-to-end test of the actual delivery path:
 * report API -> outbox -> Kafka 3.9.0 -> reports-n8n-adapter -> real n8n 1.123.104 workflow -> PostgreSQL.
 *
 * <p>The n8n stack is the isolated automation/n8n/compose.test.yaml project provisioned with the same
 * import script operators use, with disposable secrets generated here. No external notification
 * is sent. Run from services/reports-service:
 * {@code ./mvnw -B test -Dtest=N8nAutomationEndToEndTest -Dhm43.e2e=true}
 */
@EnabledIfSystemProperty(named = "hm43.e2e", matches = "true")
@Testcontainers
@SpringBootTest(properties = {
        "huellamap.events.enabled=true",
        "huellamap.events.outbox-enabled=true",
        "huellamap.events.consumer-enabled=true",
        "huellamap.events.n8n-enabled=true",
        "huellamap.events.backfill-enabled=true",
        "huellamap.events.outbox-delay-ms=200",
        "huellamap.events.recovery-delay-ms=250",
        "huellamap.events.failed-event-retry-ms=500",
        "huellamap.events.failed-event-max-backoff-ms=4000",
        "huellamap.events.max-attempts=5",
        "spring.kafka.consumer.auto-offset-reset=earliest"
})
@AutoConfigureMockMvc
class N8nAutomationEndToEndTest {
    private static final Path ROOT = Path.of("../..").toAbsolutePath().normalize();
    private static final String PROJECT = "huellamap-n8n-e2e";
    private static final String TOPIC = "hm43-" + UUID.randomUUID();
    private static final Map<String, String> STACK = new HashMap<>();
    private static final HttpClient HTTP = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1).build();
    private static boolean provisioned;

    @Container
    static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>(
            org.testcontainers.utility.DockerImageName.parse("postgis/postgis:16-3.4")
                    .asCompatibleSubstituteFor("postgres"))
            .withDatabaseName("reports").withUsername("reports").withPassword("integration-test-only");

    @Container
    static final KafkaContainer KAFKA = new KafkaContainer("apache/kafka:3.9.0")
            .withEnv("KAFKA_LISTENERS", "PLAINTEXT://0.0.0.0:9092,BROKER://0.0.0.0:9093,CONTROLLER://localhost:9094");

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) throws Exception {
        provisionN8n();
        registry.add("spring.datasource.url", POSTGRES::getJdbcUrl);
        registry.add("spring.datasource.username", POSTGRES::getUsername);
        registry.add("spring.datasource.password", POSTGRES::getPassword);
        registry.add("spring.kafka.bootstrap-servers", KAFKA::getBootstrapServers);
        registry.add("huellamap.events.topic", () -> TOPIC);
        registry.add("huellamap.events.n8n-webhook-url", N8nAutomationEndToEndTest::webhookUrl);
        registry.add("huellamap.events.n8n-webhook-secret", () -> STACK.get("N8N_WEBHOOK_SECRET"));
        registry.add("huellamap.security.issuer", () -> "http://localhost:9999/auth/realms/huellamap");
        registry.add("spring.security.oauth2.resourceserver.jwt.issuer-uri",
                () -> "http://localhost:9999/auth/realms/huellamap");
    }

    @Autowired MockMvc mockMvc;
    @Autowired JdbcTemplate jdbc;
    @Autowired ObjectMapper json;
    @Autowired KafkaTemplate<String, String> kafka;
    @Autowired ReportBackfill backfill;
    @Autowired org.springframework.core.env.Environment environment;
    @MockitoBean ObjectStorage storage;
    @MockitoBean ImageAnalysisProvider analysisProvider;

    @BeforeEach
    void storage() {
        when(storage.put(any(byte[].class), anyString())).thenAnswer(call -> "report-images/" + UUID.randomUUID());
    }

    @AfterAll
    static void removeN8nStack() throws Exception {
        if (provisioned && !Boolean.getBoolean("hm43.keep")) {
            run(List.of("docker", "compose", "--profile", "automation", "-f", "automation/n8n/compose.test.yaml",
                    "-p", PROJECT, "down", "-v", "--remove-orphans"), true);
        }
    }

    @Test
    void reportCreationTriggersExactlyOneExecutionWithinTenSecondsAndRedeliveryHasNoSecondEffect() throws Exception {
        long executionsBefore = executions();
        Instant started = Instant.now();
        UUID report = createReport("LOST", "DOG");
        UUID created = createdEvent(report);

        await(Duration.ofSeconds(10), () -> notifications(created) == 1);
        Duration elapsed = Duration.between(started, Instant.now());
        assertTrue(elapsed.compareTo(Duration.ofSeconds(10)) < 0, "processed in " + elapsed);
        await(Duration.ofSeconds(5), () -> processed(created));
        assertEquals("LOST_CREATED", n8nSql("SELECT kind FROM automation.notification WHERE event_id = '" + created + "'"));
        assertEquals(executionsBefore + 1, executions(), "exactly one workflow execution");
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM failed_event WHERE event_id = ?", Integer.class, created));

        // Crash window: the webhook succeeded but Reports lost its local commit. Kafka redelivers.
        jdbc.update("DELETE FROM processed_event WHERE event_id = ?", created);
        kafka.send(environment.getProperty("huellamap.events.topic"), report.toString(), envelope(created))
                .get(10, TimeUnit.SECONDS);
        await(Duration.ofSeconds(10), () -> processed(created));
        assertEquals(1, notifications(created), "a redelivered event has no second effect");
        assertEquals("COMPLETED:1", receipt(created));
        assertEquals(executionsBefore + 2, executions(), "the redelivery ran once and answered as duplicate");
    }

    @Test
    void eventsPublishedWhileN8nIsStoppedAreProcessedExactlyOnceAfterRestart() throws Exception {
        List<UUID> events = new ArrayList<>();
        compose("stop", "n8n");
        try {
            for (String type : List.of("LOST", "FOUND", "SIGHTED")) {
                events.add(createdEvent(createReport(type, "CAT")));
            }
            await(Duration.ofSeconds(20), () -> events.stream().allMatch(event -> "UNAVAILABLE".equals(failureKind(event))));
        } finally {
            compose("start", "n8n");
        }
        waitForWebhook();
        assertEquals(3, events.size());
        await(Duration.ofSeconds(60), () -> events.stream().allMatch(this::processed));
        for (UUID event : events) {
            assertEquals(1, notifications(event), "exactly once for " + event);
            assertEquals(0, jdbc.queryForObject(
                    "SELECT attempts FROM failed_event WHERE event_id = ?", Integer.class, event),
                    "an outage does not consume the attempt budget");
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM failed_event WHERE event_id = ? AND resolved_at IS NOT NULL",
                    Integer.class, event));
        }
    }

    @Test
    void forcedDownstreamFailureRetriesFiveTimesWithIncreasingDelaysThenDeadLettersAndCanBeRetried() throws Exception {
        n8nSql("REVOKE EXECUTE ON FUNCTION automation.complete_event(uuid, text, text, text) FROM automation_workflow");
        UUID event;
        List<Instant> attempts = new ArrayList<>();
        try {
            event = createdEvent(createReport("ADOPTION", "DOG"));
            long deadline = System.nanoTime() + Duration.ofSeconds(45).toNanos();
            int seen = 0;
            while (System.nanoTime() < deadline) {
                Map<String, Object> row = jdbc.queryForList(
                        "SELECT attempts, dead_lettered_at FROM failed_event WHERE event_id = ?", event)
                        .stream().findFirst().orElse(null);
                int current = row == null ? 0 : ((Number) row.get("attempts")).intValue();
                while (seen < current) {
                    attempts.add(Instant.now());
                    seen++;
                }
                if (row != null && row.get("dead_lettered_at") != null) break;
                Thread.sleep(25);
            }
        } finally {
            n8nSql("GRANT EXECUTE ON FUNCTION automation.complete_event(uuid, text, text, text) TO automation_workflow");
        }
        Map<String, Object> deadLetter = jdbc.queryForMap(
                "SELECT attempts, last_failure_kind, dead_lettered_at, next_attempt_at FROM failed_event WHERE event_id = ?", event);
        assertEquals(5, deadLetter.get("attempts"));
        assertEquals("TRANSIENT", deadLetter.get("last_failure_kind"));
        assertTrue(deadLetter.get("dead_lettered_at") != null && deadLetter.get("next_attempt_at") == null);
        assertEquals(5, attempts.size(), "observed attempts " + attempts);
        for (int i = 2; i < attempts.size(); i++) {
            Duration previous = Duration.between(attempts.get(i - 2), attempts.get(i - 1));
            Duration next = Duration.between(attempts.get(i - 1), attempts.get(i));
            assertTrue(next.compareTo(previous) > 0, "delays must increase: " + previous + " then " + next);
        }
        assertEquals("FAILED:5", receipt(event));
        assertEquals(0, notifications(event));
        assertFalse(processed(event));

        // Operator runbook: re-schedule the dead letter after fixing the cause.
        jdbc.update("""
                UPDATE failed_event
                   SET dead_lettered_at = NULL, attempts = 0, unavailable_retries = 0,
                       next_attempt_at = now(), updated_at = now()
                 WHERE event_id = ? AND resolved_at IS NULL AND dead_lettered_at IS NOT NULL
                """, event);
        await(Duration.ofSeconds(10), () -> processed(event));
        assertEquals(1, notifications(event));
        assertEquals("COMPLETED:6", receipt(event));
    }

    @Test
    void snapshotsAndPersonalDataNeverReachTheAutomation() throws Exception {
        UUID report = createReport("FOUND", "OTHER");
        UUID created = createdEvent(report);
        await(Duration.ofSeconds(10), () -> processed(created));
        long executionsBefore = executions();
        // The job cutoff uses the database clock; the report timestamp came from the JVM clock.
        // Align them so container clock drift cannot exclude the report from the scan.
        jdbc.update("UPDATE reports SET created_at = now() - interval '1 minute' WHERE id = ?", report);
        UUID job = UUID.randomUUID();
        backfill.start(job, new ReportBackfill.Scope(report, null, null));
        assertEquals(1, backfill.advance(job, 0, 25).orElseThrow().enqueuedCount());
        UUID snapshot = jdbc.queryForObject(
                "SELECT id FROM outbox_event WHERE aggregate_id = ? AND event_type = 'ReportSnapshot'", UUID.class, report);

        await(Duration.ofSeconds(10), () -> processed(snapshot));
        assertEquals("", receipt(snapshot), "n8n never received the snapshot");
        assertEquals(executionsBefore, executions(), "a snapshot starts no execution");

        String stored = n8nSql("SELECT coalesce(string_agg(data, ''), '') FROM execution_data")
                + n8nSql("SELECT coalesce(string_agg(message, ''), '') FROM automation.notification");
        String logs = run(List.of("docker", "compose", "--profile", "automation", "-f", "automation/n8n/compose.test.yaml",
                "-p", PROJECT, "logs", "--no-color", "n8n"), false);
        for (String sensitive : List.of("dato-sensible-hm43", "-78.4678", STACK.get("N8N_WEBHOOK_SECRET"))) {
            assertFalse(stored.contains(sensitive), "n8n data must not contain " + sensitive.substring(0, 6));
            assertFalse(logs.contains(sensitive), "n8n logs must not contain " + sensitive.substring(0, 6));
        }
    }

    private UUID createReport(String type, String species) throws Exception {
        String report = "{\"type\":\"" + type + "\",\"species\":\"" + species + "\",\"sex\":\"UNKNOWN\","
                + "\"size\":\"Small\",\"ageRange\":\"Adult\",\"colors\":[\"brown\"],"
                + "\"description\":\"dato-sensible-hm43 cerca del parque\",\"latitude\":-0.1807,"
                + "\"longitude\":-78.4678,\"locationAccuracyMeters\":20,"
                + "\"validUntil\":\"" + Instant.now().plusSeconds(86_400) + "\"}";
        String body = mockMvc.perform(multipart("/api/reports")
                        .file(new MockMultipartFile("report", "", MediaType.APPLICATION_JSON_VALUE,
                                report.getBytes(StandardCharsets.UTF_8)))
                        .with(jwt().jwt(token -> token.subject(UUID.randomUUID().toString()))))
                .andExpect(status().isCreated())
                .andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8);
        return UUID.fromString(json.readTree(body).path("id").asText());
    }

    private UUID createdEvent(UUID report) {
        return jdbc.queryForObject(
                "SELECT id FROM outbox_event WHERE aggregate_id = ? AND event_type = 'ReportCreated'", UUID.class, report);
    }

    private String envelope(UUID event) throws Exception {
        Map<String, Object> row = jdbc.queryForMap(
                "SELECT aggregate_id, event_type, payload::text AS payload FROM outbox_event WHERE id = ?", event);
        JsonNode payload = json.readTree((String) row.get("payload"));
        return json.writeValueAsString(new ReportEventEnvelope(event, (UUID) row.get("aggregate_id"),
                (String) row.get("event_type"), Instant.parse(payload.path("report").path("createdAt").asText()), payload));
    }

    private boolean processed(UUID event) {
        return Boolean.TRUE.equals(jdbc.queryForObject(
                "SELECT EXISTS(SELECT 1 FROM processed_event WHERE event_id = ?)", Boolean.class, event));
    }

    private String failureKind(UUID event) {
        return jdbc.queryForList("SELECT last_failure_kind FROM failed_event WHERE event_id = ?", String.class, event)
                .stream().findFirst().orElse(null);
    }

    private static int notifications(UUID event) {
        return Integer.parseInt(n8nSql("SELECT count(*) FROM automation.notification WHERE event_id = '" + event + "'"));
    }

    private static String receipt(UUID event) {
        return n8nSql("SELECT status || ':' || attempts FROM automation.event_receipt WHERE event_id = '" + event + "'");
    }

    private static long executions() {
        String value = n8nSql("SELECT coalesce(sum(count), 0) FROM workflow_statistics"
                + " s WHERE to_jsonb(s)->>'workflowId' = 'huellamap-report-automation'");
        return value.isEmpty() ? 0 : Long.parseLong(value);
    }

    private static void await(Duration timeout, BooleanSupplier condition) throws InterruptedException {
        long deadline = System.nanoTime() + timeout.toNanos();
        while (System.nanoTime() < deadline) {
            if (condition.getAsBoolean()) return;
            Thread.sleep(100);
        }
        fail("Condition not met within " + timeout);
    }

    private static String webhookUrl() {
        return "http://127.0.0.1:" + STACK.get("N8N_TEST_PORT") + "/webhook/huellamap-report";
    }

    private static synchronized void provisionN8n() throws Exception {
        if (provisioned) return;
        SecureRandom random = new SecureRandom();
        for (String name : List.of("N8N_ENCRYPTION_KEY", "N8N_DB_ADMIN_PASSWORD", "N8N_DB_PASSWORD",
                "N8N_AUTOMATION_DB_PASSWORD", "N8N_WEBHOOK_SECRET")) {
            byte[] bytes = new byte[36];
            random.nextBytes(bytes);
            STACK.put(name, Base64.getUrlEncoder().withoutPadding().encodeToString(bytes));
        }
        int port;
        try (ServerSocket socket = new ServerSocket(0)) {
            port = socket.getLocalPort();
        }
        STACK.put("N8N_TEST_PORT", Integer.toString(port));
        STACK.put("LOCAL_N8N_PORT", Integer.toString(port));
        STACK.put("N8N_COMPOSE_FILE", "automation/n8n/compose.test.yaml");
        STACK.put("N8N_COMPOSE_PROJECT", PROJECT);
        provisioned = true;
        run(List.of("node", "automation/n8n/import-workflow.mjs"), false);
    }

    private static void compose(String... args) throws Exception {
        List<String> command = new ArrayList<>(List.of("docker", "compose", "--profile", "automation",
                "-f", "automation/n8n/compose.test.yaml", "-p", PROJECT));
        command.addAll(List.of(args));
        run(command, false);
    }

    private static String n8nSql(String query) {
        try {
            return run(List.of("docker", "compose", "--profile", "automation", "-f", "automation/n8n/compose.test.yaml",
                    "-p", PROJECT, "exec", "-T", "n8n-db", "psql", "-At", "-v", "ON_ERROR_STOP=1",
                    "-U", "n8n_admin", "-d", "n8n", "-c", query), false).trim();
        } catch (Exception exception) {
            throw new IllegalStateException("n8n database query failed", exception);
        }
    }

    private static void waitForWebhook() throws Exception {
        await(Duration.ofSeconds(120), () -> {
            try {
                HttpResponse<Void> response = HTTP.send(HttpRequest.newBuilder(URI.create(webhookUrl()))
                        .POST(HttpRequest.BodyPublishers.ofString("{}")).header("Content-Type", "application/json")
                        .build(), HttpResponse.BodyHandlers.discarding());
                return response.statusCode() == 401;
            } catch (IOException | InterruptedException exception) {
                return false;
            }
        });
    }

    private static String run(List<String> command, boolean allowFailure) throws Exception {
        ProcessBuilder builder = new ProcessBuilder(command).directory(ROOT.toFile()).redirectErrorStream(true);
        builder.environment().putAll(STACK);
        Process process = builder.start();
        String output = new String(process.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        if (!process.waitFor(10, TimeUnit.MINUTES)) {
            process.destroyForcibly();
            throw new IllegalStateException("Timed out: " + command.get(0));
        }
        if (process.exitValue() != 0 && !allowFailure) {
            throw new IllegalStateException(command.get(0) + " " + command.get(1) + " failed with "
                    + process.exitValue() + ": " + output.substring(Math.max(0, output.length() - 800)));
        }
        return output;
    }
}
