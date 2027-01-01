package org.huellamap.search;

import co.elastic.clients.elasticsearch.ElasticsearchClient;
import co.elastic.clients.elasticsearch.core.GetResponse;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.huellamap.search.adapter.out.elasticsearch.ElasticsearchReportIndex;
import org.huellamap.search.application.IndexOperation;
import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.port.out.GenerationRegistry;
import org.huellamap.search.application.port.out.PendingIndexOperations;
import org.huellamap.search.application.port.out.ReportIndexWriter;
import org.huellamap.search.support.EventFixtures;
import org.huellamap.search.support.IntegrationTestSupport;
import org.huellamap.search.support.Reports;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * End to end through real infrastructure: Kafka record -> translator -> ledger + pending
 * operation (PostgreSQL) -> versioned write (Elasticsearch) -> REST search. Events are synthetic
 * fixtures on an isolated topic; the Reports outbox is not involved.
 */
@SpringBootTest(properties = {"huellamap.search.consumer.enabled=true",
        "management.prometheus.metrics.export.enabled=true",
        "management.endpoints.web.exposure.include=health,info,metrics,prometheus"})
@AutoConfigureMockMvc
class SearchServiceIT extends IntegrationTestSupport {
    private static final String ISOLATION = "it-live";
    private static final String TOPIC = topic(ISOLATION);
    private static final String GROUP = "search-service-" + ISOLATION;
    private static final String READ_ALIAS = "huellamap-reports-" + ISOLATION;
    private static final ProjectionTarget ACTIVE = new ProjectionTarget(READ_ALIAS + "-v1");
    private static final Duration WAIT = Duration.ofSeconds(45);

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        registerInfrastructure(registry, ISOLATION);
    }

    @Autowired
    MockMvc mvc;
    @Autowired
    KafkaTemplate<String, String> kafka;
    @Autowired
    JdbcTemplate jdbc;
    @Autowired
    ElasticsearchClient elasticsearch;
    @Autowired
    ElasticsearchReportIndex index;
    @Autowired
    PendingIndexOperations pending;
    @Autowired
    GenerationRegistry generations;
    @Autowired
    TransactionTemplate transactions;
    @Autowired
    ObjectMapper objectMapper;
    @Autowired
    io.micrometer.core.instrument.MeterRegistry meters;

    // ---- helpers ---------------------------------------------------------------------------

    private long send(UUID key, String message) throws Exception {
        return kafka.send(TOPIC, key == null ? null : key.toString(), message).get().getRecordMetadata().offset();
    }

    private long send(ObjectNode event) throws Exception {
        return send(UUID.fromString(event.get("aggregateId").asText()), EventFixtures.text(event));
    }

    private static ObjectNode created(UUID id, long version, String locality) {
        ObjectNode event = EventFixtures.snapshot("ReportCreated", id, version);
        EventFixtures.report(event).put("locality", locality);
        return event;
    }

    private static ObjectNode updated(UUID id, long version, String locality) {
        ObjectNode event = created(id, version, locality);
        event.put("eventType", "ReportUpdated");
        return event;
    }

    private JsonNode search(MockHttpServletRequestBuilder request) throws Exception {
        String body = mvc.perform(request).andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        return objectMapper.readTree(body);
    }

    private JsonNode searchLocality(String locality, String... params) throws Exception {
        MockHttpServletRequestBuilder request = get("/api/search/reports").param("locality", locality);
        for (int i = 0; i < params.length; i += 2) {
            request.param(params[i], params[i + 1]);
        }
        return search(request);
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> rawDocument(UUID id) throws Exception {
        GetResponse<Map> response = elasticsearch.get(get -> get.index(READ_ALIAS).id(id.toString()), Map.class);
        return response.found() ? (Map<String, Object>) response.source() : null;
    }

    private String outcome(UUID eventId) {
        List<String> outcomes = jdbc.queryForList(
                "SELECT outcome FROM processed_event WHERE event_id = ?", String.class, eventId);
        return outcomes.isEmpty() ? null : outcomes.get(0);
    }

    private static UUID eventId(ObjectNode event) {
        return UUID.fromString(event.get("eventId").asText());
    }

    /** Sends a marker event and waits until it is indexed, proving every earlier record was handled. */
    private void drain() throws Exception {
        UUID id = UUID.randomUUID();
        send(created(id, 0, "marker-" + id));
        await().atMost(WAIT).until(() -> rawDocument(id) != null);
    }

    // ---- scenarios -------------------------------------------------------------------------

    @Test
    void createdAndUpdatedReportIsSearchableWithoutPrivateData() throws Exception {
        UUID id = UUID.randomUUID();
        String locality = "loc-" + id;
        send(created(id, 0, locality));
        ObjectNode update = updated(id, 1, locality);
        EventFixtures.report(update).put("breed", "Labrador").put("latitude", -0.1812345).put("longitude", -78.4856789);
        send(update);

        // Wait on the search API (near real time), not on GET (real time).
        await().atMost(WAIT).until(() -> "Labrador".equals(searchLocality(locality).at("/items/0/breed").asText()));
        JsonNode page = searchLocality(locality);
        assertThat(page.get("totalElements").asLong()).isEqualTo(1);
        assertThat(page.at("/items/0/breed").asText()).isEqualTo("Labrador");
        assertThat(page.at("/items/0/latitude").asDouble()).isEqualTo(-0.181);

        Map<String, Object> source = rawDocument(id);
        assertThat(source).doesNotContainKeys("publisherId", "actorId", "reportId", "locationAccuracyMeters");
        assertThat(source.get("location")).isEqualTo(Map.of("lat", -0.181, "lon", -78.486));
    }

    @Test
    void duplicatesIdenticalVersionsAndConflictsAreToldApart() throws Exception {
        UUID id = UUID.randomUUID();
        ObjectNode event = created(id, 0, "loc-" + id);
        for (int i = 0; i < 3; i++) {
            send(event);
        }
        ObjectNode identical = event.deepCopy().put("eventId", UUID.randomUUID().toString());
        send(identical);
        ObjectNode conflicting = event.deepCopy().put("eventId", UUID.randomUUID().toString());
        EventFixtures.report(conflicting).put("breed", "Otra raza");
        long conflictOffset = send(conflicting);
        drain();

        assertThat(jdbc.queryForObject("SELECT count(*) FROM processed_event WHERE event_id = ?", Long.class, eventId(event)))
                .isEqualTo(1);
        assertThat(outcome(eventId(event))).isEqualTo("APPLIED");
        assertThat(outcome(eventId(identical))).isEqualTo("UNCHANGED");
        assertThat(outcome(eventId(conflicting))).isEqualTo("CONFLICT");
        assertThat(jdbc.queryForObject("SELECT reason_code FROM dead_letter_event WHERE topic = ? AND record_offset = ?",
                String.class, TOPIC, conflictOffset)).isEqualTo("CONFLICT");
        assertThat(rawDocument(id).get("breed")).isEqualTo(EventFixtures.report(event).get("breed").asText());
    }

    @Test
    void outOfOrderUpdateDoesNotOverwriteNewerState() throws Exception {
        UUID id = UUID.randomUUID();
        String locality = "loc-" + id;
        ObjectNode newer = created(id, 2, locality);
        EventFixtures.report(newer).put("breed", "Nuevo");
        ObjectNode older = updated(id, 1, locality);
        EventFixtures.report(older).put("breed", "Viejo");

        send(newer);
        send(older);
        await().atMost(WAIT).until(() -> outcome(eventId(older)) != null
                && searchLocality(locality).get("totalElements").asLong() == 1);

        assertThat(outcome(eventId(older))).isEqualTo("STALE");
        assertThat(searchLocality(locality).at("/items/0/breed").asText()).isEqualTo("Nuevo");
    }

    @Test
    void removalIsVersionedAndALaterVersionPublishesAgain() throws Exception {
        UUID id = UUID.randomUUID();
        String locality = "loc-" + id;
        send(created(id, 0, locality));
        ObjectNode closed = EventFixtures.closed(id, 1);
        send(closed);
        ObjectNode late = updated(id, 0, locality);
        send(late);
        await().atMost(WAIT).until(() -> outcome(eventId(late)) != null);
        drain();

        assertThat(outcome(eventId(closed))).isEqualTo("APPLIED");
        assertThat(outcome(eventId(late))).isEqualTo("STALE");
        assertThat(rawDocument(id)).isNull();

        ObjectNode republished = EventFixtures.snapshot("ReportSnapshot", id, 2);
        EventFixtures.report(republished).put("locality", locality);
        send(republished);
        await().atMost(WAIT).until(() -> searchLocality(locality).get("totalElements").asLong() == 1);
        assertThat(rawDocument(id).get("aggregateVersion")).isEqualTo(2);
    }

    @Test
    void snapshotRedeliveryAfterInboxExpiryCannotResurrectAClosedReport() throws Exception {
        UUID id = UUID.randomUUID();
        ObjectNode snapshot = EventFixtures.snapshot("ReportSnapshot", id, 1);
        send(snapshot);
        send(EventFixtures.closed(id, 2));
        drain();
        assertThat(rawDocument(id)).isNull();

        // Model inbox pruning for just this synthetic event. The durable ledger is retained.
        jdbc.update("DELETE FROM processed_event WHERE event_id = ?", eventId(snapshot));
        send(snapshot);
        drain();

        assertThat(outcome(eventId(snapshot))).isEqualTo("STALE");
        assertThat(rawDocument(id)).isNull();
    }

    @Test
    void staleVersionedWritesNeverReplaceOrDeleteANewerDocument() throws Exception {
        UUID id = UUID.randomUUID();
        assertThat(index.apply(new IndexOperation(ACTIVE, id, 5, Reports.document(id), UUID.randomUUID())))
                .isEqualTo(ReportIndexWriter.Result.WRITTEN);

        assertThat(index.apply(new IndexOperation(ACTIVE, id, 3, null, UUID.randomUUID())))
                .isEqualTo(ReportIndexWriter.Result.SUPERSEDED);
        assertThat(index.apply(new IndexOperation(ACTIVE, id, 4, Reports.document(id), UUID.randomUUID())))
                .isEqualTo(ReportIndexWriter.Result.SUPERSEDED);
        await().atMost(WAIT).until(() -> rawDocument(id) != null);
        assertThat(rawDocument(id).get("aggregateVersion")).isEqualTo(5);
    }

    @Test
    void schema1EventsAreRecordedButNotIndexed() throws Exception {
        UUID id = UUID.randomUUID();
        ObjectNode legacy = EventFixtures.json("v1/report-created.json");
        legacy.put("eventId", UUID.randomUUID().toString()).put("aggregateId", id.toString());
        send(legacy);

        await().atMost(WAIT).until(() -> outcome(eventId(legacy)) != null);
        assertThat(outcome(eventId(legacy))).isEqualTo("SKIPPED");
        assertThat(rawDocument(id)).isNull();
    }

    @Test
    void invalidMessagesAreQuarantinedWithoutTheirBodyAndTheConsumerKeepsGoing() throws Exception {
        UUID id = UUID.randomUUID();
        String secret = "telefono-0999-" + id;
        long brokenOffset = send(null, "this is not json " + secret);
        ObjectNode future = created(id, 0, "loc-" + id);
        ((ObjectNode) future.get("payload")).put("schemaVersion", 99);
        long futureOffset = send(future);
        ObjectNode fractional = created(UUID.randomUUID(), 0, "loc-" + id);
        ((ObjectNode) fractional.get("payload")).put("schemaVersion", 2.5);
        long fractionalOffset = send(fractional);
        drain();

        List<Map<String, Object>> rows = jdbc.queryForList("""
                SELECT record_offset, reason_code, payload_sha256 FROM dead_letter_event
                 WHERE topic = ? AND record_offset IN (?, ?, ?) ORDER BY record_offset
                """, TOPIC, brokenOffset, futureOffset, fractionalOffset);
        assertThat(rows).extracting(row -> row.get("reason_code"))
                .containsExactly("INVALID_JSON", "UNSUPPORTED_SCHEMA_VERSION", "INVALID_SCHEMA_VERSION");
        assertThat(rows).allSatisfy(row -> assertThat((String) row.get("payload_sha256")).hasSize(64));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM dead_letter_event WHERE detail LIKE ? OR event_id LIKE ?",
                Long.class, "%" + secret + "%", "%" + secret + "%")).isZero();
        assertThat(rawDocument(id)).isNull();
    }

    @Test
    void filtersSortingPaginationGeoAndVisibility() throws Exception {
        String locality = "barrio-" + UUID.randomUUID();
        Instant base = Instant.parse("2026-11-01T00:00:00Z");
        List<UUID> ids = new ArrayList<>();
        double[][] points = {{-0.180, -78.480}, {-0.181, -78.481}, {-0.190, -78.490}, {-0.250, -78.550}, {-0.180, -78.482}};
        for (int i = 0; i < 5; i++) {
            UUID id = UUID.randomUUID();
            ids.add(id);
            ObjectNode event = EventFixtures.withTimestamps(created(id, 0, locality), base.plusSeconds(i * 3600L));
            ObjectNode report = EventFixtures.report(event);
            report.put("latitude", points[i][0]).put("longitude", points[i][1]);
            report.put("type", i % 2 == 0 ? "LOST" : "FOUND");
            report.set("colors", objectMapper.valueToTree(i == 4 ? List.of("Café", "Blanco") : List.of("Negro")));
            report.put("description", i == 3 ? "Gato atigrado con collar azul" : "Perro mediano sin placa " + i);
            send(event);
        }
        UUID expired = UUID.randomUUID();
        ObjectNode expiredEvent = created(expired, 0, locality);
        EventFixtures.report(expiredEvent).put("validUntil", "2026-01-01T00:00:00Z");
        send(expiredEvent);
        drain();
        await().atMost(WAIT).until(() -> rawDocument(expired) != null);

        JsonNode all = searchLocality(locality);
        assertThat(all.get("totalElements").asLong()).as("expired report is hidden").isEqualTo(5);
        assertThat(all.at("/items/0/id").asText()).as("newest first").isEqualTo(ids.get(4).toString());

        Set<String> seen = new HashSet<>();
        for (int page = 0; page < 3; page++) {
            JsonNode result = searchLocality(locality, "size", "2", "page", String.valueOf(page), "sort", "OLDEST");
            assertThat(result.get("totalPages").asInt()).isEqualTo(3);
            result.get("items").forEach(item -> assertThat(seen.add(item.get("id").asText())).isTrue());
        }
        assertThat(seen).hasSize(5);

        assertThat(searchLocality(locality, "type", "FOUND").get("totalElements").asLong()).isEqualTo(2);
        assertThat(searchLocality(locality.toUpperCase(), "color", "cafe").at("/items/0/id").asText())
                .as("locality and colors are case and accent insensitive").isEqualTo(ids.get(4).toString());
        assertThat(searchLocality(locality, "q", "colar azul").at("/items/0/id").asText())
                .as("fuzzy text").isEqualTo(ids.get(3).toString());

        JsonNode near = searchLocality(locality, "nearLatitude", "-0.180", "nearLongitude", "-78.480",
                "radiusMeters", "500", "sort", "DISTANCE");
        assertThat(near.get("totalElements").asLong()).isEqualTo(3);
        assertThat(near.at("/items/0/id").asText()).isEqualTo(ids.get(0).toString());
        assertThat(near.at("/items/0/distanceMeters").asDouble()).isZero();
        assertThat(near.at("/items/2/distanceMeters").asDouble()).isGreaterThan(near.at("/items/1/distanceMeters").asDouble());
    }

    @Test
    void pendingOperationLeftByACrashIsRecoveredByTheSweep() {
        UUID id = UUID.randomUUID();
        // State right after a ledger commit whose process died before writing to Elasticsearch.
        transactions.executeWithoutResult(status ->
                pending.enqueue(new IndexOperation(ACTIVE, id, 0, Reports.document(id), UUID.randomUUID())));

        await().atMost(WAIT).until(() -> rawDocument(id) != null
                && jdbc.queryForObject("SELECT count(*) FROM index_operation WHERE report_id = ?", Long.class, id) == 0);
    }

    @Test
    void consumerRetriesBoundedlyPausesAndRecoversAfterAnIndexOutage() throws Exception {
        drain();
        UUID id = UUID.randomUUID();
        ObjectNode event = created(id, 0, "loc-" + id);
        var docker = ELASTICSEARCH.getDockerClient();
        docker.pauseContainerCmd(ELASTICSEARCH.getContainerId()).exec();
        long offset;
        try {
            offset = send(event);
            // The decision is committed in PostgreSQL, the write is pending, and the offset is held.
            await().atMost(WAIT).until(() -> "APPLIED".equals(outcome(eventId(event))));
            await().atMost(Duration.ofSeconds(90)).until(() -> consumerHealth().contains("\"suspended\":true"));
            assertThat(jdbc.queryForObject("SELECT count(*) FROM index_operation WHERE report_id = ?", Long.class, id))
                    .isEqualTo(1);
            // The committed position is the next offset to read: it must not move past this record.
            assertThat(committedOffset(GROUP, TOPIC)).as("offset not committed before success").isLessThanOrEqualTo(offset);
            assertThat(consumerHealth()).contains("\"status\":\"OUT_OF_SERVICE\"");
        } finally {
            docker.unpauseContainerCmd(ELASTICSEARCH.getContainerId()).exec();
        }

        await().atMost(Duration.ofSeconds(90)).until(() -> rawDocument(id) != null);
        await().atMost(WAIT).until(() -> committedOffset(GROUP, TOPIC) == offset + 1);
        await().atMost(WAIT).until(() -> consumerHealth().contains("\"suspended\":false"));
        await().atMost(WAIT).until(() -> pending.count() == 0);
        assertThat(meters.find("search.consumer.failures").tag("category", "index-unavailable")
                .tag("kind", "TRANSIENT").counter()).isNotNull();
    }

    @Test
    void healthMetricsAndOpenApiAreExposed() throws Exception {
        drain();
        mvc.perform(get("/actuator/health/readiness")).andExpect(status().isOk());
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());
        assertThat(consumerHealth()).contains("\"running\":true", "\"lag\":0");
        assertThat(meters.find("search.events.processed").tag("outcome", "APPLIED").counter().count()).isPositive();
        assertThat(meters.find("search.consumer.lag").tag("partition", "0").gauge().value()).isZero();
        assertThat(meters.find("search.index.pending.operations").gauge()).isNotNull();
        assertThat(meters.find("search.consumer.suspended").gauge().value()).isZero();
        // Metrics are operational data: unlike health they are not anonymous.
        mvc.perform(get("/actuator/metrics")).andExpect(status().isUnauthorized());
        mvc.perform(get("/actuator/prometheus")).andExpect(status().isUnauthorized());
        mvc.perform(get("/actuator/prometheus").with(jwt().authorities(new SimpleGrantedAuthority("ROLE_ADMIN"))))
                .andExpect(status().isForbidden());
        assertThat(mvc.perform(get("/actuator/prometheus").with(jwt().authorities(new SimpleGrantedAuthority("ROLE_METRICS_READER"))))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString()).contains("search_consumer_lag");
        mvc.perform(get("/actuator/metrics").with(jwt().authorities(new SimpleGrantedAuthority("ROLE_METRICS_READER"))))
                .andExpect(status().isForbidden());
        assertThat(generations.active()).contains(ACTIVE);

        String spec = mvc.perform(get("/v3/api-docs")).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
        assertThat(spec).contains("/api/search/reports", "ReportSearchItem", "SearchPage");
        // Exported for review and for contracts/openapi/search-service.json.
        Path output = Path.of("target", "openapi", "search-service.json");
        Files.createDirectories(output.getParent());
        Files.writeString(output, objectMapper.writerWithDefaultPrettyPrinter().writeValueAsString(objectMapper.readTree(spec)));
    }

    private String consumerHealth() throws Exception {
        return mvc.perform(get("/actuator/health/consumer")).andReturn().getResponse().getContentAsString();
    }
}
