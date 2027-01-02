package org.huellamap.reports;

import org.huellamap.reports.application.port.ObjectStorage;
import org.huellamap.reports.application.port.ImageAnalysisProvider;
import org.huellamap.reports.api.ImageAnalysisResponse;
import org.huellamap.reports.application.AnalysisRateLimiter;
import org.springframework.jdbc.core.JdbcTemplate;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.http.HttpMethod;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.huellamap.reports.application.PublicPhotoAccess;
import java.net.URI;
import java.time.Duration;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.request;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@Testcontainers
@SpringBootTest(properties = {
        "huellamap.events.enabled=false",
        "N8N_ENABLED=false",
        "huellamap.events.backfill-enabled=true",
        "management.prometheus.metrics.export.enabled=true",
        "management.endpoints.web.exposure.include=health,info,prometheus",
        "spring.kafka.listener.auto-startup=false",
        "spring.kafka.admin.auto-create=false"
})
@AutoConfigureMockMvc
class ReportsServiceIntegrationTest {
    @Container
    static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>(
            org.testcontainers.utility.DockerImageName.parse("postgis/postgis:16-3.4")
                    .asCompatibleSubstituteFor("postgres"))
            .withDatabaseName("reports")
            .withUsername("reports")
            .withPassword("integration-test-only");

    @DynamicPropertySource
    static void databaseProperties(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", POSTGRES::getJdbcUrl);
        registry.add("spring.datasource.username", POSTGRES::getUsername);
        registry.add("spring.datasource.password", POSTGRES::getPassword);
        registry.add("huellamap.security.issuer", () -> "http://localhost:9999/auth/realms/huellamap");
        registry.add("spring.security.oauth2.resourceserver.jwt.issuer-uri",
                () -> "http://localhost:9999/auth/realms/huellamap");
    }

    @Autowired
    MockMvc mockMvc;

    @Autowired
    AnalysisRateLimiter rateLimiter;

    @Autowired
    JdbcTemplate jdbc;

    @MockitoBean
    ObjectStorage storage;

    @MockitoBean
    ImageAnalysisProvider analysisProvider;

    @BeforeEach
    void setUp() {
        when(storage.put(any(byte[].class), anyString())).thenAnswer(call -> "report-images/" + UUID.randomUUID());
    }

    @Autowired
    org.huellamap.reports.infrastructure.ReportRepository repository;

    @Autowired
    com.fasterxml.jackson.databind.ObjectMapper json;

    @Autowired
    org.huellamap.reports.application.port.ReportBackfill backfill;

    @Autowired
    org.springframework.transaction.PlatformTransactionManager transactions;

    @Test
    @org.springframework.transaction.annotation.Transactional
    void outboxClaimsKeepAggregateOrderAndIgnoreStaleCompletion() throws Exception {
        UUID aggregate = UUID.fromString(createReport(UUID.randomUUID(), false));
        UUID otherAggregate = UUID.fromString(createReport(UUID.randomUUID(), false));
        UUID first = UUID.randomUUID();
        UUID second = UUID.randomUUID();
        UUID independent = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO outbox_event (id, aggregate_id, event_type, payload, created_at)
                VALUES (?, ?, 'ReportClosed', '{}', '1970-01-01T00:00:01Z'),
                       (?, ?, 'ReportClosed', '{}', '1970-01-01T00:00:02Z'),
                       (?, ?, 'ReportClosed', '{}', '1970-01-01T00:00:03Z')
                """, first, aggregate, second, aggregate, independent, otherAggregate);

        var claimed = repository.claimOutboxRecord().orElseThrow();
        assertEquals(first, claimed.id());
        assertEquals(independent, repository.claimOutboxRecord().orElseThrow().id());
        jdbc.update("UPDATE outbox_event SET claimed_until = now() - interval '1 second' WHERE id = ?", first);
        var reclaimed = repository.claimOutboxRecord().orElseThrow();
        assertEquals(first, reclaimed.id());
        assertEquals(claimed.attempts() + 1, reclaimed.attempts());
        repository.markOutboxPublished(claimed);
        repository.markOutboxFailure(reclaimed, "INVALID_EVENT_CONTRACT", true);

        assertEquals(Boolean.TRUE, jdbc.queryForObject("""
                SELECT published_at IS NULL AND parked_at IS NOT NULL FROM outbox_event WHERE id = ?
                """, Boolean.class, first));
        assertEquals(second, repository.claimOutboxRecord().orElseThrow().id());
    }

    @Test
    void onlyTheAccountOfPrometheusReadsTheMetricsAndNothingElse() throws Exception {
        String endpoint = "/actuator/prometheus";
        mockMvc.perform(get(endpoint)).andExpect(status().isUnauthorized());
        for (String role : new String[]{"USER", "ORGANIZATION", "ADMIN", "ORGANIZATION_SERVICE"}) {
            mockMvc.perform(get(endpoint).with(jwt().authorities(new SimpleGrantedAuthority("ROLE_" + role))))
                    .andExpect(status().isForbidden());
        }
        // Keycloak gives USER to every account. Even so, the one of Prometheus never acts as a person.
        mockMvc.perform(get("/api/reports/mine").with(jwt().authorities(new SimpleGrantedAuthority("ROLE_USER"),
                new SimpleGrantedAuthority("ROLE_METRICS_READER")))).andExpect(status().isForbidden());
        mockMvc.perform(get(endpoint).with(jwt().authorities(new SimpleGrantedAuthority("ROLE_METRICS_READER"))))
                .andExpect(status().isOk())
                .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.content()
                        .string(org.hamcrest.Matchers.containsString("reports_outbox_pending")));
    }

    @Test
    void outboxRecoversFiftyQueuedEventsWithTwoPublishersAndReplaysTheOriginalId() throws Exception {
        UUID aggregate = UUID.fromString(createReport(UUID.randomUUID(), false));
        try {
            // History of an isolated aggregate. Keep the fixture count independent of the create endpoint.
            jdbc.update("DELETE FROM outbox_event WHERE aggregate_id = ?", aggregate);
            // The other tests of this class leave real events. All of them must meet the contract, and none may
            // stay pending: a publisher would take them instead of the fixture.
            @SuppressWarnings("unchecked")
            org.springframework.kafka.core.KafkaTemplate<String, String> online =
                    org.mockito.Mockito.mock(org.springframework.kafka.core.KafkaTemplate.class);
            when(online.send(anyString(), anyString(), anyString()))
                    .thenReturn(java.util.concurrent.CompletableFuture.completedFuture(null));
            var drain = new org.huellamap.reports.application.OutboxPublisher(repository, online, json, "reports.events", 3);
            while (drain.publishOne()) {
                // One event for each call.
            }
            var quarantined = jdbc.queryForList(
                    "SELECT event_type, payload::text FROM outbox_event WHERE last_error = 'INVALID_EVENT_CONTRACT'");
            assertTrue(quarantined.isEmpty(), () -> "Real events were parked: " + quarantined);
            var ids = new java.util.ArrayList<UUID>();
            String payload = json.createObjectNode().put("reportId", aggregate.toString())
                    .put("reason", "REUNITED").toString();
            for (int index = 0; index < 50; index++) {
                UUID id = UUID.randomUUID();
                ids.add(id);
                jdbc.update("""
                        INSERT INTO outbox_event (id, aggregate_id, event_type, payload, created_at)
                        VALUES (?, ?, 'ReportClosed', ?::jsonb, to_timestamp(?))
                        """, id, aggregate, payload, index + 1);
            }
            @SuppressWarnings("unchecked")
            org.springframework.kafka.core.KafkaTemplate<String, String> kafka =
                    org.mockito.Mockito.mock(org.springframework.kafka.core.KafkaTemplate.class);
            var state = new java.util.concurrent.atomic.AtomicReference<>("OFFLINE");
            var entered = new java.util.concurrent.CountDownLatch(1);
            var release = new java.util.concurrent.CountDownLatch(1);
            var delivered = new java.util.concurrent.CopyOnWriteArrayList<UUID>();
            when(kafka.send(eq("reports.events"), eq(aggregate.toString()), anyString())).thenAnswer(call -> {
                UUID id = UUID.fromString(json.readTree(call.getArgument(2, String.class)).get("eventId").asText());
                if (state.get().equals("OFFLINE")) {
                    return java.util.concurrent.CompletableFuture.failedFuture(new IllegalStateException("broker unavailable"));
                }
                if (state.compareAndSet("BLOCK_FIRST", "ONLINE")) {
                    entered.countDown();
                    assertTrue(release.await(10, java.util.concurrent.TimeUnit.SECONDS));
                }
                delivered.add(id);
                return java.util.concurrent.CompletableFuture.completedFuture(null);
            });
            var publisher = new org.huellamap.reports.application.OutboxPublisher(repository, kafka, json, "reports.events", 3);
            var second = new org.huellamap.reports.application.OutboxPublisher(repository, kafka, json, "reports.events", 3);

            publisher.publishPending();
            assertEquals(50, jdbc.queryForObject("""
                    SELECT count(*) FROM outbox_event WHERE aggregate_id = ? AND published_at IS NULL
                    """, Integer.class, aggregate));
            assertTrue(delivered.isEmpty());

            state.set("BLOCK_FIRST");
            try (var workers = java.util.concurrent.Executors.newVirtualThreadPerTaskExecutor()) {
                var firstSend = workers.submit(publisher::publishPending);
                try {
                    assertTrue(entered.await(10, java.util.concurrent.TimeUnit.SECONDS));
                    assertTrue(!second.publishOne(), "A second publisher must not overtake the in-flight row");
                    assertTrue(delivered.isEmpty());
                } finally {
                    release.countDown();
                }
                firstSend.get(20, java.util.concurrent.TimeUnit.SECONDS);
            }
            assertEquals(ids, delivered);
            assertEquals(50, jdbc.queryForObject("""
                    SELECT count(*) FROM outbox_event WHERE aggregate_id = ? AND published_at IS NOT NULL
                    """, Integer.class, aggregate));

            UUID replayId = UUID.randomUUID();
            jdbc.update("""
                    INSERT INTO outbox_event (id, aggregate_id, event_type, payload, attempts)
                    VALUES (?, ?, 'ReportClosed', ?::jsonb, 2)
                    """, replayId, aggregate, payload);
            state.set("OFFLINE");
            publisher.publishPending();
            assertEquals(Boolean.TRUE, jdbc.queryForObject("""
                    SELECT parked_at IS NOT NULL AND published_at IS NULL FROM outbox_event WHERE id = ?
                    """, Boolean.class, replayId));
            assertEquals(1, jdbc.update("""
                    UPDATE outbox_event SET parked_at = NULL, claimed_until = NULL, attempts = 0
                     WHERE id = ? AND parked_at IS NOT NULL AND published_at IS NULL
                       AND last_error <> 'INVALID_EVENT_CONTRACT'
                       AND (claimed_until IS NULL OR claimed_until < now())
                    """, replayId));
            state.set("ONLINE");
            publisher.publishPending();
            assertEquals(replayId, delivered.getLast());
            assertEquals(51, delivered.size());
        } finally {
            jdbc.update("DELETE FROM outbox_event WHERE aggregate_id = ?", aggregate);
            jdbc.update("DELETE FROM reports WHERE id = ?", aggregate);
        }
    }

    @Test
    void snapshotReadsVersionAndStateAfterAConcurrentReportUpdateCommits() throws Exception {
        UUID owner = UUID.randomUUID();
        UUID id = UUID.fromString(createReport(owner, false));
        UUID job = UUID.randomUUID();
        backfill.start(job, new org.huellamap.reports.application.port.ReportBackfill.Scope(id, null, null));
        var edited = new java.util.concurrent.CountDownLatch(1);
        var release = new java.util.concurrent.CountDownLatch(1);
        try (var threads = java.util.concurrent.Executors.newVirtualThreadPerTaskExecutor()) {
            var writer = threads.submit(() ->
                    new org.springframework.transaction.support.TransactionTemplate(transactions).executeWithoutResult(status -> {
                        jdbc.update("UPDATE reports SET breed = 'Labrador', version = version + 1 WHERE id = ?", id);
                        edited.countDown();
                        try {
                            assertTrue(release.await(10, java.util.concurrent.TimeUnit.SECONDS));
                        } catch (InterruptedException exception) {
                            Thread.currentThread().interrupt();
                            throw new IllegalStateException(exception);
                        }
                    }));
            try {
                assertTrue(edited.await(10, java.util.concurrent.TimeUnit.SECONDS));
                var reader = threads.submit(() -> backfill.advance(job, 0, 25).orElseThrow());
                assertThrows(java.util.concurrent.TimeoutException.class,
                        () -> reader.get(200, java.util.concurrent.TimeUnit.MILLISECONDS));
                release.countDown();
                assertEquals(1, reader.get(10, java.util.concurrent.TimeUnit.SECONDS).enqueuedCount());
                writer.get(10, java.util.concurrent.TimeUnit.SECONDS);
            } finally {
                release.countDown();
            }
        }
        var event = json.readTree(jdbc.queryForObject("""
                SELECT payload::text FROM outbox_event WHERE aggregate_id = ? AND event_type = 'ReportSnapshot'
                """, String.class, id));
        assertEquals(1, event.path("aggregateVersion").asLong());
        assertEquals("Labrador", event.at("/report/breed").asText());
    }

    @Test
    void upgradesReportsV6WithoutRewritingExistingOutboxRows() throws Exception {
        jdbc.execute("CREATE DATABASE reports_hm42_upgrade");
        String url = POSTGRES.getJdbcUrl().replace("/reports?", "/reports_hm42_upgrade?");
        var migration = org.flywaydb.core.Flyway.configure()
                .dataSource(url, POSTGRES.getUsername(), POSTGRES.getPassword());
        try (var connection = java.sql.DriverManager.getConnection(url, POSTGRES.getUsername(), POSTGRES.getPassword());
             var sql = connection.createStatement()) {
            sql.execute("CREATE EXTENSION postgis");
            migration.target("6").load().migrate();
            sql.execute("""
                    INSERT INTO reports (id, publisher_id, type, species, sex, size, age_range, colors, description,
                                         valid_until)
                    VALUES ('10000000-0000-4000-8000-000000000001', gen_random_uuid(), 'LOST', 'DOG', 'UNKNOWN',
                            'Small', 'Adult', ARRAY['brown'], 'Synthetic upgrade report', now() + interval '1 day')
                    """);
            sql.execute("""
                    INSERT INTO outbox_event (aggregate_id, event_type, payload)
                    VALUES ('10000000-0000-4000-8000-000000000001', 'ReportCreated', '{"schemaVersion":1}')
                    """);
            migration.target("7").load().migrate();
            try (var row = sql.executeQuery("SELECT payload->>'schemaVersion' FROM outbox_event")) {
                assertTrue(row.next());
                assertEquals("1", row.getString(1));
            }
            try (var row = sql.executeQuery("SELECT count(*) FROM report_backfill")) {
                assertTrue(row.next());
                assertEquals(0, row.getInt(1));
            }
        }
    }

    @Test
    void upgradesV7FailedEventsToClassifiedRetriesAndDeadLetters() throws Exception {
        jdbc.execute("CREATE DATABASE reports_hm43_upgrade");
        String url = POSTGRES.getJdbcUrl().replace("/reports?", "/reports_hm43_upgrade?");
        var migration = org.flywaydb.core.Flyway.configure()
                .dataSource(url, POSTGRES.getUsername(), POSTGRES.getPassword());
        try (var connection = java.sql.DriverManager.getConnection(url, POSTGRES.getUsername(), POSTGRES.getPassword());
             var sql = connection.createStatement()) {
            sql.execute("CREATE EXTENSION postgis");
            migration.target("7").load().migrate();
            sql.execute("""
                    INSERT INTO failed_event (id, event_id, event_type, payload, attempts, next_attempt_at, resolved_at)
                    VALUES ('20000000-0000-4000-8000-000000000001', gen_random_uuid(), 'ReportCreated', '{}', 9,
                            now(), NULL),
                           ('20000000-0000-4000-8000-000000000002', NULL, NULL, 'not json', 1, NULL, NULL),
                           ('20000000-0000-4000-8000-000000000003', gen_random_uuid(), 'ReportCreated', '{}', 3,
                            NULL, now())
                    """);
            migration.target("8").load().migrate();
            try (var row = sql.executeQuery("""
                    SELECT id::text, attempts, unavailable_retries, last_failure_kind,
                           dead_lettered_at IS NOT NULL, next_attempt_at IS NOT NULL
                      FROM failed_event ORDER BY id
                    """)) {
                assertTrue(row.next());
                assertEquals(0, row.getInt(2), "scheduled legacy row gets a fresh failure budget");
                assertEquals(9, row.getInt(3));
                assertEquals(null, row.getString(4));
                assertEquals(false, row.getBoolean(5));
                assertEquals(true, row.getBoolean(6));
                assertTrue(row.next());
                assertEquals("MALFORMED", row.getString(4), "unscheduled legacy row becomes a dead letter");
                assertEquals(true, row.getBoolean(5));
                assertTrue(row.next());
                assertEquals(3, row.getInt(2), "resolved rows are untouched");
                assertEquals(false, row.getBoolean(5));
            }
        }
    }

    @Test
    void backfillRequiresAdminAndResumesAfterARolledBackBatch() throws Exception {
        var owner = UUID.randomUUID();
        var from = jdbc.queryForObject("SELECT clock_timestamp()", java.sql.Timestamp.class).toInstant();
        UUID first = UUID.fromString(createReport(owner, false));
        UUID second = UUID.fromString(createReport(owner, false));
        UUID job = UUID.randomUUID();
        String path = "/api/reports/admin/backfills/" + job;
        var admin = jwt().jwt(token -> token.subject(UUID.randomUUID().toString()))
                .authorities(new SimpleGrantedAuthority("ROLE_ADMIN"));
        String scope = "{\"createdFrom\":\"" + from + "\"}";
        mockMvc.perform(request(HttpMethod.PUT, path).contentType(MediaType.APPLICATION_JSON).content(scope)
                        .with(jwt().authorities(new SimpleGrantedAuthority("ROLE_USER"))))
                .andExpect(status().isForbidden());
        mockMvc.perform(request(HttpMethod.PUT, path).contentType(MediaType.APPLICATION_JSON).content(scope).with(admin))
                .andExpect(status().isOk()).andExpect(jsonPath("$.nextBatch").value(0));
        mockMvc.perform(request(HttpMethod.PUT, path).contentType(MediaType.APPLICATION_JSON).content("{}").with(admin))
                .andExpect(status().isConflict());
        mockMvc.perform(request(HttpMethod.POST, path + "/batches/1").with(admin))
                .andExpect(status().isConflict());

        jdbc.execute("""
                ALTER TABLE outbox_event ADD CONSTRAINT hm42_reject_snapshot CHECK (event_type <> 'ReportSnapshot') NOT VALID
                """);
        try {
            mockMvc.perform(request(HttpMethod.POST, path + "/batches/0?limit=1").with(admin))
                    .andExpect(status().isServiceUnavailable());
        } finally {
            jdbc.execute("ALTER TABLE outbox_event DROP CONSTRAINT hm42_reject_snapshot");
        }
        mockMvc.perform(get(path).with(admin))
                .andExpect(status().isOk()).andExpect(jsonPath("$.nextBatch").value(0))
                .andExpect(jsonPath("$.enqueuedCount").value(0));
        mockMvc.perform(request(HttpMethod.POST, path + "/batches/0?limit=1").with(admin))
                .andExpect(status().isOk()).andExpect(jsonPath("$.enqueuedCount").value(1));
        mockMvc.perform(request(HttpMethod.POST, path + "/batches/0?limit=1").with(admin))
                .andExpect(status().isOk()).andExpect(jsonPath("$.enqueuedCount").value(1));

        UUID cursor = jdbc.queryForObject("SELECT cursor_id FROM report_backfill WHERE id = ?", UUID.class, job);
        UUID remaining = first.equals(cursor) ? second : first;
        mockMvc.perform(request(HttpMethod.POST, "/api/reports/" + remaining + "/close")
                        .with(admin)
                        .contentType(MediaType.APPLICATION_JSON).content("{\"reason\":\"REMOVED\"}"))
                .andExpect(status().isOk());
        mockMvc.perform(request(HttpMethod.POST, path + "/batches/1").with(admin))
                .andExpect(status().isOk()).andExpect(jsonPath("$.complete").value(true))
                .andExpect(jsonPath("$.enqueuedCount").value(2));
        var snapshot = json.readTree(jdbc.queryForObject("""
                SELECT payload::text FROM outbox_event WHERE aggregate_id = ? AND event_type = 'ReportSnapshot'
                """, String.class, remaining));
        assertEquals(1, snapshot.path("aggregateVersion").asLong());
        assertEquals("REMOVED", snapshot.at("/report/status").asText());
        assertEquals(0, snapshot.at("/report/images").size());
        assertTrue(snapshot.at("/report/description").isMissingNode());
    }

    @Test
    void persistsPrivateSafeVersionedEventsAndRollsBackTheDomainWithTheOutbox() throws Exception {
        UUID owner = UUID.randomUUID();
        UUID id = UUID.fromString(createReport(owner, false));
        mockMvc.perform(patch("/api/reports/{id}", id)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"breed\":\"Labrador\"}"))
                .andExpect(status().isOk());
        mockMvc.perform(request(HttpMethod.POST, "/api/reports/" + id + "/close")
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"reason\":\"REUNITED\"}"))
                .andExpect(status().isOk());
        UUID snapshotId = repository.enqueueSnapshot(id).orElseThrow();

        var events = jdbc.queryForList("""
                SELECT id, event_type, payload::text AS body FROM outbox_event WHERE aggregate_id = ?
                ORDER BY (payload->>'aggregateVersion')::bigint,
                         CASE WHEN event_type = 'ReportSnapshot' THEN 1 ELSE 0 END
                """, id);
        assertEquals(java.util.List.of("ReportCreated", "ReportUpdated", "ReportClosed", "ReportSnapshot"),
                events.stream().map(event -> event.get("event_type")).toList());
        assertEquals(snapshotId, events.get(3).get("id"));
        long[] versions = {0, 1, 2, 2};
        for (int index = 0; index < versions.length; index++) {
            var payload = json.readTree(events.get(index).get("body").toString());
            assertEquals(2, payload.path("schemaVersion").asInt());
            assertEquals(versions[index], payload.path("aggregateVersion").asLong());
            assertEquals(id.toString(), payload.path("report").path("id").asText());
            org.junit.jupiter.api.Assertions.assertFalse(payload.toString().contains(owner.toString()));
            org.junit.jupiter.api.Assertions.assertFalse(payload.path("report").has("locationAccuracyMeters"));
            if (index >= 2) {
                var report = payload.path("report");
                assertEquals("REUNITED", report.path("closureReason").asText());
                assertEquals(report.path("updatedAt"), report.path("closedAt"));
                org.junit.jupiter.api.Assertions.assertFalse(report.has("description"));
            }
        }

        jdbc.execute("""
                ALTER TABLE outbox_event ADD CONSTRAINT hm41_reject_create CHECK (event_type <> 'ReportCreated') NOT VALID
                """);
        UUID failingOwner = UUID.randomUUID();
        try {
            assertThrows(Exception.class, () -> createReport(failingOwner, false));
            assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM reports WHERE publisher_id = ?", Integer.class,
                    failingOwner));
        } finally {
            jdbc.execute("ALTER TABLE outbox_event DROP CONSTRAINT hm41_reject_create");
        }
    }

    @Test
    @org.junit.jupiter.api.condition.EnabledIfSystemProperty(named = "hm41.e2e", matches = "true")
    void publishesActualReportsEventsToSearchAndAnalytics(@org.junit.jupiter.api.io.TempDir(cleanup = org.junit.jupiter.api.io.CleanupMode.ON_SUCCESS)
                                                           java.nio.file.Path logs)
            throws Exception {
        String topic = "hm41-" + UUID.randomUUID();
        try (var broker = new org.testcontainers.kafka.KafkaContainer("apache/kafka:3.9.0")
                    .withEnv("KAFKA_LISTENERS",
                            "PLAINTEXT://0.0.0.0:9092,BROKER://0.0.0.0:9093,CONTROLLER://localhost:9094");
             var elastic = new org.testcontainers.containers.GenericContainer<>(
                     "docker.elastic.co/elasticsearch/elasticsearch:8.17.3")
                    .withEnv("discovery.type", "single-node")
                    .withEnv("xpack.security.enabled", "false")
                    .withEnv("ES_JAVA_OPTS", "-Xms512m -Xmx512m")
                    .withExposedPorts(9200)
                    .waitingFor(org.testcontainers.containers.wait.strategy.Wait.forHttp(
                            "/_cluster/health?wait_for_status=yellow&timeout=60s")
                            .withStartupTimeout(Duration.ofMinutes(3)))) {
            org.testcontainers.lifecycle.Startables.deepStart(broker, elastic).join();
            jdbc.execute("CREATE SCHEMA IF NOT EXISTS analytics");
            jdbc.execute("CREATE SCHEMA IF NOT EXISTS search");
            try (var admin = org.apache.kafka.clients.admin.Admin.create(
                    java.util.Map.of("bootstrap.servers", broker.getBootstrapServers()))) {
                admin.createTopics(java.util.List.of(new org.apache.kafka.clients.admin.NewTopic(topic, 1, (short) 1)))
                        .all().get(30, java.util.concurrent.TimeUnit.SECONDS);
            }
            String elasticUrl = "http://" + elastic.getHost() + ":" + elastic.getMappedPort(9200);
            var producer = new org.springframework.kafka.core.DefaultKafkaProducerFactory<String, String>(java.util.Map.of(
                    "bootstrap.servers", broker.getBootstrapServers(),
                    "key.serializer", "org.apache.kafka.common.serialization.StringSerializer",
                    "value.serializer", "org.apache.kafka.common.serialization.StringSerializer"));
            Process search = null;
            Process analytics = null;
            try {
                search = startProjection("search", topic, broker.getBootstrapServers(), elasticUrl, logs);
                analytics = startProjection("analytics", topic, broker.getBootstrapServers(), elasticUrl, logs);
                UUID owner = UUID.randomUUID();
                UUID id = UUID.fromString(createReport(owner, false));
                var publisher = new org.huellamap.reports.application.OutboxPublisher(repository,
                        new org.springframework.kafka.core.KafkaTemplate<>(producer), json, topic, 360);
                publisher.publishOne();
                assertProjection(id, "PUBLISHED", 0, elasticUrl, search, analytics, logs);
                mockMvc.perform(patch("/api/reports/{id}", id)
                                .with(jwt().jwt(token -> token.subject(owner.toString())))
                                .contentType(MediaType.APPLICATION_JSON).content("{\"breed\":\"Labrador\"}"))
                        .andExpect(status().isOk());
                publisher.publishOne();
                assertProjection(id, "PUBLISHED", 1, elasticUrl, search, analytics, logs);
                mockMvc.perform(request(HttpMethod.POST, "/api/reports/" + id + "/close")
                                .with(jwt().jwt(token -> token.subject(owner.toString())))
                                .contentType(MediaType.APPLICATION_JSON).content("{\"reason\":\"REUNITED\"}"))
                        .andExpect(status().isOk());
                publisher.publishOne();
                assertProjection(id, "CLOSED", 2, elasticUrl, search, analytics, logs);
                UUID job = UUID.randomUUID();
                backfill.start(job, new org.huellamap.reports.application.port.ReportBackfill.Scope(id, null, null));
                assertEquals(1, backfill.advance(job, 0, 25).orElseThrow().enqueuedCount());
                UUID snapshot = jdbc.queryForObject(
                        "SELECT id FROM outbox_event WHERE aggregate_id = ? AND event_type = 'ReportSnapshot'",
                        UUID.class, id);
                publisher.publishOne();
                assertSnapshotConsumed(snapshot);
                assertEquals(4, jdbc.queryForObject(
                        "SELECT count(*) FROM outbox_event WHERE aggregate_id = ? AND published_at IS NOT NULL",
                        Integer.class, id));
                verifyKafkaContract(broker.getBootstrapServers(), topic, id, logs);
            } finally {
                if (search != null) search.destroyForcibly().waitFor();
                if (analytics != null) analytics.destroyForcibly().waitFor();
                producer.destroy();
            }
        }
    }

    private void assertSnapshotConsumed(UUID snapshot) throws InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(30).toNanos();
        while (System.nanoTime() < deadline) {
            if (Boolean.TRUE.equals(jdbc.queryForObject("""
                    SELECT EXISTS (SELECT 1 FROM search.processed_event WHERE event_id = ?)
                       AND EXISTS (SELECT 1 FROM analytics.processed_event WHERE event_id = ?)
                    """, Boolean.class, snapshot, snapshot))) {
                return;
            }
            Thread.sleep(250);
        }
        throw new AssertionError("Both projections must record the snapshot");
    }

    private void verifyKafkaContract(String bootstrap, String topic, UUID id, java.nio.file.Path logs) throws Exception {
        var records = new java.util.ArrayList<String>();
        try (var consumer = new org.apache.kafka.clients.consumer.KafkaConsumer<String, String>(java.util.Map.of(
                "bootstrap.servers", bootstrap, "group.id", UUID.randomUUID().toString(), "auto.offset.reset", "earliest",
                "key.deserializer", "org.apache.kafka.common.serialization.StringDeserializer",
                "value.deserializer", "org.apache.kafka.common.serialization.StringDeserializer"))) {
            consumer.subscribe(java.util.List.of(topic));
            long deadline = System.nanoTime() + Duration.ofSeconds(30).toNanos();
            while (records.size() < 4 && System.nanoTime() < deadline) {
                for (var record : consumer.poll(Duration.ofSeconds(1))) {
                    assertEquals(id.toString(), record.key());
                    records.add(record.value());
                }
            }
        }
        assertEquals(4, records.size());
        var events = records.stream().map(message -> {
            try {
                return json.readTree(message);
            } catch (com.fasterxml.jackson.core.JsonProcessingException exception) {
                throw new AssertionError(exception);
            }
        }).toList();
        assertEquals(java.util.List.of("ReportCreated", "ReportUpdated", "ReportClosed", "ReportSnapshot"),
                events.stream().map(event -> event.path("eventType").asText()).toList());
        assertEquals(events.get(0).at("/payload/report/createdAt"), events.get(0).path("occurredAt"));
        assertEquals(events.get(1).at("/payload/report/updatedAt"), events.get(1).path("occurredAt"));
        assertEquals(events.get(2).at("/payload/closedAt"), events.get(2).path("occurredAt"));
        java.nio.file.Path messages = java.nio.file.Files.write(logs.resolve("events.jsonl"), records);
        var validationLog = logs.resolve("schema-validation.log");
        Process validator = new ProcessBuilder("python", "../../contracts/events/reports/validate.py", messages.toString())
                .redirectErrorStream(true).redirectOutput(validationLog.toFile()).start();
        if (!validator.waitFor(30, java.util.concurrent.TimeUnit.SECONDS)) {
            validator.destroyForcibly().waitFor();
            throw new AssertionError("Schema validation timed out");
        }
        assertEquals(0, validator.exitValue(), () -> "Kafka schema validation failed. See " + validationLog);
    }

    private Process startProjection(String service, String topic, String kafka, String elastic,
                                    java.nio.file.Path logs) throws Exception {
        var jar = java.nio.file.Path.of("..", service + "-service", "target", service + "-service.jar");
        assertTrue(java.nio.file.Files.isRegularFile(jar), "Package " + service + " before running HM-41 E2E");
        var builder = new ProcessBuilder(java.nio.file.Path.of(System.getProperty("java.home"), "bin", "java").toString(),
                "-Xmx384m", "-jar", jar.toString(), "--server.port=0", "--spring.kafka.bootstrap-servers=" + kafka,
                "--spring.datasource.url=" + POSTGRES.getJdbcUrl() + "&currentSchema=" + service,
                "--spring.datasource.username=" + POSTGRES.getUsername(),
                "--spring.datasource.password=" + POSTGRES.getPassword(),
                "--spring.flyway.default-schema=" + service, "--spring.elasticsearch.uris=" + elastic,
                "--huellamap." + service + ".consumer.enabled=true", "--huellamap." + service + ".events.topic=" + topic,
                "--huellamap.search.index.refresh-on-write=true");
        return builder.redirectErrorStream(true).redirectOutput(logs.resolve(service + ".log").toFile()).start();
    }

    private void assertProjection(UUID id, String status, int version, String elastic, Process search,
                                  Process analytics, java.nio.file.Path logs) throws Exception {
        var client = java.net.http.HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();
        var request = java.net.http.HttpRequest.newBuilder(URI.create(elastic + "/huellamap-reports/_doc/" + id))
                .timeout(Duration.ofSeconds(3)).build();
        long deadline = System.nanoTime() + Duration.ofSeconds(100).toNanos();
        while (System.nanoTime() < deadline && search.isAlive() && analytics.isAlive()) {
            var response = client.send(request, java.net.http.HttpResponse.BodyHandlers.ofString());
            var document = json.readTree(response.body());
            var facts = Boolean.TRUE.equals(jdbc.queryForObject(
                    "SELECT to_regclass('analytics.report_fact') IS NOT NULL", Boolean.class))
                    ? jdbc.queryForList("""
                            SELECT status, lifecycle_version, closure_reason, closed_at
                            FROM analytics.report_fact WHERE report_id = ?
                            """, id)
                    : java.util.List.<java.util.Map<String, Object>>of();
            boolean searchMatches = "CLOSED".equals(status)
                    ? response.statusCode() == 404 && !document.has("error")
                    : response.statusCode() == 200
                        && (version == 0 || "Labrador".equals(document.at("/_source/breed").asText()));
            if (searchMatches && facts.size() == 1 && status.equals(facts.getFirst().get("status"))
                    && ((Number) facts.getFirst().get("lifecycle_version")).intValue() == version) {
                if ("CLOSED".equals(status)) {
                    assertEquals("REUNITED", facts.getFirst().get("closure_reason"));
                    org.junit.jupiter.api.Assertions.assertNotNull(facts.getFirst().get("closed_at"));
                }
                return;
            }
            Thread.sleep(500);
        }
        throw new AssertionError("Expected both projections at " + status + " v" + version
                + ". Logs: " + logs);
    }

    @Test
    void createsPublishesAndListsReportWithServerOwnedPublisherId() throws Exception {
        UUID owner = UUID.randomUUID();
        String reportId = createReport(owner, false);

        mockMvc.perform(get("/api/reports"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].id").value(reportId))
                .andExpect(jsonPath("$[0].publisherId").doesNotExist())
                .andExpect(jsonPath("$[0].status").value("PUBLISHED"))
                .andExpect(jsonPath("$[0].latitude").value(-0.181));

        mockMvc.perform(get("/api/reports")
                        .param("nearLatitude", "-0.181")
                        .param("nearLongitude", "-78.468")
                        .param("radiusMeters", "100"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].id").value(reportId));

        mockMvc.perform(get("/api/reports")
                        .param("nearLatitude", "0")
                        .param("nearLongitude", "0")
                        .param("radiusMeters", "100"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").isEmpty());

        mockMvc.perform(get("/api/reports/mine").with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].id").value(reportId));
    }

    @Test
    void onlyOwnerCanUpdateAndUnknownOwnershipFieldsAreRejected() throws Exception {
        UUID owner = UUID.randomUUID();
        UUID other = UUID.randomUUID();
        String reportId = createReport(owner, false);

        mockMvc.perform(patch("/api/reports/{id}", reportId)
                        .with(jwt().jwt(token -> token.subject(other.toString())))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"description\":\"Changed\"}"))
                .andExpect(status().isForbidden());

        mockMvc.perform(multipart("/api/reports")
                        .file(jsonPart("{\"type\":\"LOST\",\"species\":\"DOG\",\"sex\":\"UNKNOWN\","
                                + "\"size\":\"Small\",\"ageRange\":\"Adult\",\"colors\":[\"brown\"],"
                                + "\"description\":\"A dog\",\"latitude\":-0.18,\"longitude\":-78.48,"
                                + "\"locationAccuracyMeters\":20,\"validUntil\":\""
                                + Instant.now().plusSeconds(86_400).toString()
                                + "\",\"publisherId\":\"" + other + "\"}"))
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isBadRequest());
    }

    @Test
    void ownerCanEditAReport() throws Exception {
        UUID owner = UUID.randomUUID();
        String reportId = createReport(owner, false);

        mockMvc.perform(patch("/api/reports/{id}", reportId)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"description\":\"Updated description\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.description").value("Updated description"));
    }

    @Test
    void createsReportWithoutLocationWhenBrowserGeolocationIsUnavailable() throws Exception {
        UUID owner = UUID.randomUUID();
        String report = "{\"type\":\"FOUND\",\"species\":\"CAT\",\"sex\":\"UNKNOWN\","
                + "\"size\":\"Small\",\"ageRange\":\"Adult\",\"colors\":[\"black\"],"
                + "\"description\":\"A cat reported by a neighbor\","
                + "\"validUntil\":\"" + Instant.now().plusSeconds(86_400) + "\","
                + "\"locality\":\"Quito\"}";

        mockMvc.perform(multipart("/api/reports")
                        .file(jsonPart(report))
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.latitude").doesNotExist())
                .andExpect(jsonPath("$.longitude").doesNotExist())
                .andExpect(jsonPath("$.locationAccuracyMeters").doesNotExist())
                .andExpect(jsonPath("$.locality").value("Quito"));
    }

    @Test
    void appliesConfiguredDefaultExpirationWhenDeadlineIsOmitted() throws Exception {
        UUID owner = UUID.randomUUID();
        String report = "{\"type\":\"ADOPTION\",\"species\":\"CAT\",\"sex\":\"FEMALE\","
                + "\"size\":\"Small\",\"ageRange\":\"Young\",\"colors\":[\"white\"],"
                + "\"description\":\"A cat looking for a home\"}";

        String body = mockMvc.perform(multipart("/api/reports")
                        .file(jsonPart(report))
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.validUntil").exists())
                .andReturn()
                .getResponse()
                .getContentAsString(StandardCharsets.UTF_8);

        Instant validUntil = Instant.parse(com.jayway.jsonpath.JsonPath.read(body, "$.validUntil"));
        Instant expected = Instant.now().plus(Duration.ofDays(30));
        assertTrue(Duration.between(validUntil, expected).abs().toMinutes() < 5);
    }

    @Test
    void ownerCanClearStoredCoordinatesWhenAddressChangesWithoutANewPoint() throws Exception {
        UUID owner = UUID.randomUUID();
        String reportId = createReport(owner, false);

        mockMvc.perform(patch("/api/reports/{id}", reportId)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"locality\":\"Centro histórico\",\"clearCoordinates\":true}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.latitude").doesNotExist())
                .andExpect(jsonPath("$.longitude").doesNotExist())
                .andExpect(jsonPath("$.locationAccuracyMeters").doesNotExist())
                .andExpect(jsonPath("$.locality").value("Centro histórico"));

        mockMvc.perform(patch("/api/reports/{id}", reportId)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"clearCoordinates\":true,\"latitude\":-0.2,\"longitude\":-78.5,"
                                + "\"locationAccuracyMeters\":20}"))
                .andExpect(status().isBadRequest());
    }

    @Test
    void createsSightedReportWithThePersistedSightedType() throws Exception {
        UUID owner = UUID.randomUUID();
        String report = "{\"type\":\"SIGHTED\",\"species\":\"DOG\",\"sex\":\"UNKNOWN\","
                + "\"size\":\"Medium\",\"ageRange\":\"Adult\",\"colors\":[\"brown\"],"
                + "\"description\":\"A dog was seen near the park\","
                + "\"validUntil\":\"" + Instant.now().plusSeconds(86_400) + "\"}";

        mockMvc.perform(multipart("/api/reports")
                        .file(jsonPart(report))
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.type").value("SIGHTED"));
    }

    @Test
    void retainsEventsInTheDatabaseOutboxWhileN8nIsDisabled() throws Exception {
        UUID owner = UUID.randomUUID();
        String reportId = createReport(owner, false);

        Integer pendingEvents = jdbc.queryForObject(
                "SELECT count(*) FROM outbox_event WHERE aggregate_id = ? AND published_at IS NULL",
                Integer.class,
                UUID.fromString(reportId));

        assertTrue(pendingEvents != null && pendingEvents > 0);
    }

    @Test
    void enforcesTheAnalysisLimitAcrossDatabaseBackedRequests() {
        UUID subject = UUID.randomUUID();
        for (int request = 0; request < 10; request++) {
            rateLimiter.check(subject);
        }

        ResponseStatusException rejected = assertThrows(ResponseStatusException.class, () -> rateLimiter.check(subject));
        assertEquals(429, rejected.getStatusCode().value());
    }

    @ParameterizedTest
    @CsvSource({
            "ANON, LIST, PUBLIC, 200",
            "ANON, DETAIL, PUBLIC, 200",
            "OTHER, DETAIL, PUBLIC, 200",
            "OWNER, DETAIL, PUBLIC, 200",
            "ANON, CREATE, PUBLIC, 401",
            "ANON, UPDATE, PUBLIC, 401",
            "ANON, CLOSE, PUBLIC, 401",
            "OTHER, UPDATE, PUBLIC, 403",
            "OTHER, CLOSE, PUBLIC, 403",
            "OWNER, UPDATE, PUBLIC, 200",
            "OWNER, CLOSE, PUBLIC, 200",
            "ADMIN, UPDATE, PUBLIC, 200",
            "ANON, DETAIL, CLOSED, 403",
            "OTHER, DETAIL, EXPIRED, 403",
            "OWNER, DETAIL, CLOSED, 200",
            "OWNER, DETAIL, EXPIRED, 200",
            "ANON, IMAGE, PUBLIC, 401",
            "OTHER, IMAGE, PUBLIC, 403",
            "OWNER, IMAGE, CLOSED, 200",
            "ADMIN, IMAGE, CLOSED, 200",
            "ANON, SIGN, PUBLIC, 200",
            "OTHER, SIGN, PUBLIC, 200",
            "ANON, SIGN, PRIVATE_IMAGE, 404",
            "ANON, SIGN, CLOSED, 404",
            "ANON, SIGN, EXPIRED, 404",
            "ANON, SIGN, CROSS_REPORT, 404",
            "ANON, SIGN, UNKNOWN, 404",
            "ANON, DETAIL, UNKNOWN, 404",
            "OWNER, IMAGE, UNKNOWN, 404",
            "OWNER, CLOSE, UNKNOWN, 404"
    })
    void reportAuthorization(String actor, String operation, String visibility, int expected) throws Exception {
        UUID owner = UUID.randomUUID();
        String report = createReport(owner, false);
        UUID image = UUID.randomUUID();
        String key = "report-images/" + UUID.randomUUID();
        // Omitting public_display also exercises the migration default for historical rows.
        jdbc.update("""
                INSERT INTO report_images (id, report_id, object_key, content_type, size_bytes)
                VALUES (?, ?::uuid, ?, 'image/png', 3)
                """, image, report, key);
        if (!visibility.equals("PRIVATE_IMAGE")) {
            jdbc.update("UPDATE report_images SET public_display = true WHERE id = ?", image);
        }
        switch (visibility) {
            case "CLOSED" -> jdbc.update("UPDATE reports SET status = 'CLOSED', closure_reason = 'REUNITED' WHERE id = ?::uuid", report);
            case "EXPIRED" -> jdbc.update("UPDATE reports SET created_at = now() - interval '2 days', valid_until = now() - interval '1 minute' WHERE id = ?::uuid", report);
            case "CROSS_REPORT" -> report = createReport(owner, false);
            case "UNKNOWN" -> report = UUID.randomUUID().toString();
            default -> { }
        }
        String detail = "/api/reports/" + report;
        String photo = detail + "/images/" + image;
        var call = switch (operation) {
            case "LIST" -> get("/api/reports");
            case "DETAIL" -> get(detail);
            case "CREATE" -> multipart("/api/reports");
            case "UPDATE" -> request(HttpMethod.PATCH, detail).contentType(MediaType.APPLICATION_JSON)
                    .content("{\"description\":\"Updated\"}");
            case "CLOSE" -> request(HttpMethod.POST, detail + "/close").contentType(MediaType.APPLICATION_JSON)
                    .content("{\"reason\":\"REUNITED\"}");
            case "IMAGE" -> get(photo);
            case "SIGN" -> get(photo + "/public-url");
            default -> throw new IllegalArgumentException(operation);
        };
        if (!actor.equals("ANON")) {
            UUID subject = actor.equals("OWNER") ? owner : UUID.randomUUID();
            call.with(jwt().jwt(token -> token.subject(subject.toString()))
                    .authorities(new SimpleGrantedAuthority(actor.equals("ADMIN") ? "ROLE_ADMIN" : "ROLE_USER")));
        }
        when(storage.get(key)).thenReturn(new byte[]{1, 2, 3});
        when(storage.signGet(eq(key), eq(Duration.ofSeconds(900)))).thenReturn(
                new PublicPhotoAccess(URI.create("https://example.invalid/photo"), Instant.now().plusSeconds(900)));
        var result = mockMvc.perform(call).andExpect(status().is(expected));
        if (operation.equals("SIGN") && expected == 200) {
            verify(storage).signGet(key, Duration.ofSeconds(900));
            result.andExpect(jsonPath("$.expiresAt").exists())
                    .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.header()
                            .string("Cache-Control", "no-store"));
        } else {
            verify(storage, never()).signGet(anyString(), any());
        }
    }

    @ParameterizedTest
    @CsvSource({"false, 0", "true, 1"})
    void imagePublicationRequiresExplicitOwnerConsent(boolean consent, int expectedPublicImages) throws Exception {
        UUID owner = UUID.randomUUID();
        String report = """
                {"type":"LOST","species":"DOG","sex":"UNKNOWN","size":"Small","ageRange":"Adult",
                 "colors":["brown"],"description":"Photo consent test","validUntil":"%s"%s}
                """.formatted(Instant.now().plusSeconds(3600), consent ? ",\"publishImage\":true" : "");
        byte[] png = java.util.Base64.getDecoder().decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGOoBwAAgQCA05RTSgAAAABJRU5ErkJggg==");
        var call = multipart("/api/reports").file(jsonPart(report))
                .file(new MockMultipartFile("image", "consent.png", "image/png", png))
                .with(jwt().jwt(token -> token.subject(owner.toString())));
        String body = mockMvc.perform(call).andExpect(status().isCreated())
                .andExpect(jsonPath("$.images[0].publicDisplay").value(consent))
                .andReturn().getResponse().getContentAsString();
        String id = com.jayway.jsonpath.JsonPath.read(body, "$.id");
        mockMvc.perform(get("/api/reports/{id}", id))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.images.length()").value(expectedPublicImages));
        var eventPayload = json.readTree(jdbc.queryForObject(
                "SELECT payload::text FROM outbox_event WHERE aggregate_id = ? AND event_type = 'ReportCreated'",
                String.class, UUID.fromString(id)));
        var eventImages = eventPayload.at("/report/images");
        assertEquals(expectedPublicImages, eventImages.size());
        if (consent) {
            assertTrue(eventImages.get(0).path("publicDisplay").booleanValue());
            assertEquals("image/png", eventImages.get(0).path("contentType").asText());
            assertEquals(3, eventImages.get(0).size());
        }
        if (consent) {
            mockMvc.perform(multipart("/api/reports").file(jsonPart(report))
                            .with(jwt().jwt(token -> token.subject(owner.toString()))))
                    .andExpect(status().isBadRequest());
        }
    }

    @Test
    void publicProjectionRoundsHistoricalCoordinatesAndHidesPrivateFields() throws Exception {
        UUID owner = UUID.randomUUID();
        String id = createReport(owner, false);
        jdbc.update("""
                UPDATE reports SET location = ST_SetSRID(ST_MakePoint(-78.467812, -0.180712), 4326)::geography
                WHERE id = ?::uuid
                """, id);
        UUID image = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO report_images (id, report_id, object_key, content_type, size_bytes)
                VALUES (?, ?::uuid, 'report-images/historical', 'image/png', 3)
                """, image, id);
        mockMvc.perform(get("/api/reports/{id}", id))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.latitude").value(-0.181))
                .andExpect(jsonPath("$.longitude").value(-78.468))
                .andExpect(jsonPath("$.locationAccuracyMeters").doesNotExist())
                .andExpect(jsonPath("$.publisherId").doesNotExist())
                .andExpect(jsonPath("$.email").doesNotExist())
                .andExpect(jsonPath("$.subject").doesNotExist())
                .andExpect(jsonPath("$.images").isEmpty());
        jdbc.update("UPDATE report_images SET public_display = true WHERE id = ?", image);
        mockMvc.perform(get("/api/reports/{id}", id))
                .andExpect(jsonPath("$.images[0].id").value(image.toString()))
                .andExpect(jsonPath("$.images[0].objectKey").doesNotExist())
                .andExpect(jsonPath("$.images[0].sizeBytes").doesNotExist())
                .andExpect(jsonPath("$.images[0].publicDisplay").doesNotExist());
    }

    @Test
    void publicSignatureIsCappedByReportExpiryAndClientCannotSupplyAnObjectReference() throws Exception {
        String report = createReport(UUID.randomUUID(), false);
        Instant deadline = Instant.now().plusSeconds(80);
        jdbc.update("UPDATE reports SET valid_until = ? WHERE id = ?::uuid",
                java.sql.Timestamp.from(deadline), report);
        UUID image = UUID.randomUUID();
        String key = "report-images/" + UUID.randomUUID();
        jdbc.update("""
                INSERT INTO report_images (id, report_id, object_key, content_type, size_bytes, public_display)
                VALUES (?, ?::uuid, ?, 'image/png', 3, true)
                """, image, report, key);
        when(storage.signGet(eq(key), any(Duration.class))).thenAnswer(call -> {
            Duration duration = call.getArgument(1);
            assertTrue(duration.toSeconds() > 0 && duration.toSeconds() <= 80);
            return new PublicPhotoAccess(URI.create("https://example.invalid/photo"), deadline.minusSeconds(1));
        });
        mockMvc.perform(get("/api/reports/{id}/images/{image}/public-url", report, image)
                        .param("objectKey", "report-images/other"))
                .andExpect(status().isBadRequest());
        verify(storage, never()).signGet(anyString(), any());
        mockMvc.perform(get("/api/reports/{id}/images/{image}/public-url", report, image))
                .andExpect(status().isOk());
        verify(storage).signGet(eq(key), any(Duration.class));
        verify(storage, never()).signGet(eq("report-images/other"), any());
        when(storage.signGet(eq(key), any(Duration.class))).thenReturn(
                new PublicPhotoAccess(URI.create("https://example.invalid/photo"), deadline.plusSeconds(1)));
        mockMvc.perform(get("/api/reports/{id}/images/{image}/public-url", report, image))
                .andExpect(status().isNotFound());
    }

    @Test
    void imageAnalysisRequiresAuthenticationAndManualCreationWorksWithoutGroq() throws Exception {
        UUID owner = UUID.randomUUID();
        MockMultipartFile image = analysisImage();
        mockMvc.perform(multipart("/api/reports/analyze-image").file(image))
                .andExpect(status().isUnauthorized());
        mockMvc.perform(multipart("/api/reports/analyze-image").file(image)
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isServiceUnavailable());
        assertTrue(!createReport(owner, false).isBlank());
    }

    @Test
    void analysisReturnsSpanishSuggestionsForAnAuthenticatedCallerAndEnforcesItsOwnQuota() throws Exception {
        UUID owner = UUID.randomUUID();
        when(analysisProvider.available()).thenReturn(true);
        when(analysisProvider.analyze(any(), any())).thenReturn(new ImageAnalysisResponse(
                true, "CAT", null, "Siamés", null, "UNKNOWN", java.util.List.of("blanco"),
                "Gato de pelaje blanco.", 0.8, true));
        mockMvc.perform(multipart("/api/reports/analyze-image").file(analysisImage())
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isOk()).andExpect(jsonPath("$.animalPresent").value(true))
                .andExpect(jsonPath("$.description").value("Gato de pelaje blanco."));
        for (int count = 1; count < 10; count++) {
            rateLimiter.check(owner);
        }
        mockMvc.perform(multipart("/api/reports/analyze-image").file(analysisImage())
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isTooManyRequests());
        verify(analysisProvider).analyze(any(), any());
    }

    private static MockMultipartFile analysisImage() {
        byte[] png = java.util.Base64.getDecoder().decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGOoBwAAgQCA05RTSgAAAABJRU5ErkJggg==");
        return new MockMultipartFile("image", "analysis.png", "image/png", png);
    }

    @Test
    void ownerCanSetEditAndClearOptionalBreedWithPublicSerialization() throws Exception {
        UUID owner = UUID.randomUUID();
        String withBreed = createReport(owner, false, ",\"breed\":\" Labrador retriever \"");
        String withoutBreed = createReport(owner, false);

        mockMvc.perform(get("/api/reports/{id}", withoutBreed))
                .andExpect(status().isOk()).andExpect(jsonPath("$.breed").doesNotExist());
        mockMvc.perform(get("/api/reports/{id}", withBreed))
                .andExpect(status().isOk()).andExpect(jsonPath("$.breed").value("Labrador retriever"))
                .andExpect(jsonPath("$.publisherId").doesNotExist());
        assertEquals("Labrador retriever", jdbc.queryForObject(
                "SELECT breed FROM reports WHERE id = ?", String.class, UUID.fromString(withBreed)));

        mockMvc.perform(patch("/api/reports/{id}", withBreed)
                        .with(jwt().jwt(token -> token.subject(UUID.randomUUID().toString())))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"breed\":\"Mestizo\"}"))
                .andExpect(status().isForbidden());
        mockMvc.perform(patch("/api/reports/{id}", withBreed)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"breed\":\"Mestizo\"}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.breed").value("Mestizo"));
        mockMvc.perform(patch("/api/reports/{id}", withBreed)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"description\":\"Texto actualizado\"}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.breed").value("Mestizo"));
        mockMvc.perform(patch("/api/reports/{id}", withBreed)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"breed\":\"\"}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.breed").doesNotExist());
        assertEquals(null, jdbc.queryForObject("SELECT breed FROM reports WHERE id = ?", String.class,
                UUID.fromString(withBreed)));
    }

    /** Each page brings its photos in one query. The answers must be the ones that one query for each report gave. */
    @Test
    void aPageOfReportsHasItsOwnPhotosInTwoQueries() throws Exception {
        String place = "Fotos " + UUID.randomUUID();
        UUID owner = UUID.randomUUID();
        UUID other = UUID.randomUUID();
        UUID locality = UUID.randomUUID();
        jdbc.update("INSERT INTO locality (id, name) VALUES (?, ?)", locality, place);
        // 30 reports: none, one, two or three photos, every second photo private, two publishers. One is closed and one expired.
        for (int index = 0; index < 30; index++) {
            UUID report = UUID.randomUUID();
            jdbc.update("""
                    INSERT INTO reports (id, publisher_id, type, species, sex, size, age_range, colors, description, location,
                        location_accuracy_meters, locality_id, valid_until, created_at, status, closure_reason)
                    VALUES (?, ?, 'LOST', 'DOG', 'UNKNOWN', 'Small', 'Adult', '{brown}', ?, ST_SetSRID(ST_MakePoint(-78.46, -0.18), 4326)::geography,
                        20, ?, now() + ? * interval '1 day', now() - interval '10 days' - ? * interval '1 minute', ?, ?)
                    """, report, index % 2 == 0 ? owner : other, "Reporte " + index, locality, index == 7 ? -1 : 5, index,
                    index == 4 ? "CLOSED" : "PUBLISHED", index == 4 ? "REUNITED" : null);
            for (int photo = 0; photo < index % 4; photo++) {
                // The newest row is the first one written, so the order comes from the query.
                jdbc.update("""
                        INSERT INTO report_images (report_id, object_key, content_type, size_bytes, public_display, created_at)
                        VALUES (?, ?, 'image/png', ?, ?, now() - ? * interval '1 minute')
                        """, report, "page/" + report + "/" + photo, 100 + photo, photo % 2 == 0, photo);
            }
        }
        var visible = jdbc.queryForList("SELECT id FROM reports WHERE locality_id = ? AND status = 'PUBLISHED' AND valid_until > now() "
                + "ORDER BY created_at DESC", UUID.class, locality);
        assertEquals(28, visible.size());

        // Public pages: no report repeated or lost, in order, equal to the detail of each one, only with its own public photos.
        var listed = new java.util.ArrayList<com.fasterxml.jackson.databind.JsonNode>();
        for (int page = 0; page < 4; page++) {
            var items = json.readTree(mockMvc.perform(get("/api/reports").param("locality", place).param("size", "10")
                    .param("page", String.valueOf(page))).andExpect(status().isOk()).andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8));
            assertEquals(new int[]{10, 10, 8, 0}[page], items.size());
            items.forEach(listed::add);
        }
        assertEquals(visible, listed.stream().map(item -> UUID.fromString(item.get("id").asText())).toList());
        int photos = 0;
        for (var item : listed) {
            String id = item.get("id").asText();
            assertEquals(json.readTree(mockMvc.perform(get("/api/reports/{id}", id)).andExpect(status().isOk())
                    .andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8)), item);
            assertEquals(jdbc.queryForList("SELECT id::text FROM report_images WHERE report_id = ?::uuid AND public_display ORDER BY created_at",
                    String.class, id), item.get("images").findValuesAsText("id"));
            assertTrue(item.findParents("publisherId").isEmpty() && item.findParents("sizeBytes").isEmpty());
            photos += item.get("images").size();
        }
        assertEquals(jdbc.queryForObject("SELECT count(*) FROM report_images i JOIN reports r ON r.id = i.report_id WHERE r.locality_id = ? "
                + "AND r.status = 'PUBLISHED' AND r.valid_until > now() AND i.public_display", Integer.class, locality), photos);

        // The private list needs a session, and has only the reports of its account, with their private photos.
        mockMvc.perform(get("/api/reports/mine")).andExpect(status().isUnauthorized());
        for (UUID account : new UUID[]{owner, other}) {
            var mine = json.readTree(mockMvc.perform(get("/api/reports/mine").param("size", "50")
                    .with(jwt().jwt(token -> token.subject(account.toString())))).andExpect(status().isOk())
                    .andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8));
            assertEquals(15, mine.size());
            for (var item : mine) {
                assertEquals(account.toString(), item.get("publisherId").asText());
                assertEquals(jdbc.queryForList("SELECT id::text FROM report_images WHERE report_id = ?::uuid ORDER BY created_at",
                        String.class, item.get("id").asText()), item.get("images").findValuesAsText("id"));
            }
        }

        // Outside a transaction each query takes one connection.
        var queries = new java.util.concurrent.atomic.AtomicInteger();
        var counted = new org.springframework.jdbc.datasource.DelegatingDataSource(java.util.Objects.requireNonNull(jdbc.getDataSource())) {
            @Override
            public java.sql.Connection getConnection() throws java.sql.SQLException {
                queries.incrementAndGet();
                return super.getConnection();
            }
        };
        var measured = new org.huellamap.reports.infrastructure.ReportRepository(new JdbcTemplate(counted),
                new org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate(counted), json);
        assertEquals(20, measured.search(null, null, place, null, null, null, 0, 20).size());
        assertEquals(2, queries.getAndSet(0));
        assertEquals(15, measured.findByPublisher(owner, 0, 50).size());
        assertEquals(2, queries.getAndSet(0));
        assertEquals(0, measured.search(null, null, place, null, null, null, 9, 20).size());
        assertEquals(1, queries.get());
    }

    private String createReport(UUID owner, boolean addSpoofedOwner) throws Exception {
        return createReport(owner, addSpoofedOwner, "");
    }

    private String createReport(UUID owner, boolean addSpoofedOwner, String extraFields) throws Exception {
        String report = "{\"type\":\"LOST\",\"species\":\"DOG\",\"sex\":\"UNKNOWN\","
                + "\"size\":\"Small\",\"ageRange\":\"Adult\",\"colors\":[\"brown\"],"
                + "\"description\":\"Brown dog near the park\",\"latitude\":-0.1807,"
                + "\"longitude\":-78.4678,\"locationAccuracyMeters\":20,"
                + "\"validUntil\":\"" + Instant.now().plusSeconds(86_400) + "\""
                + (addSpoofedOwner ? ",\"publisherId\":\"" + UUID.randomUUID() + "\"" : "") + extraFields + "}";
        String body = mockMvc.perform(multipart("/api/reports")
                        .file(jsonPart(report))
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                        .andExpect(status().isCreated())
                        .andExpect(jsonPath("$.publisherId").value(owner.toString()))
                        .andReturn()
                        .getResponse()
                        .getContentAsString(StandardCharsets.UTF_8);
        return com.jayway.jsonpath.JsonPath.read(body, "$.id");
    }

    private static MockMultipartFile jsonPart(String content) {
        return new MockMultipartFile("report", "", MediaType.APPLICATION_JSON_VALUE,
                content.getBytes(StandardCharsets.UTF_8));
    }
}
