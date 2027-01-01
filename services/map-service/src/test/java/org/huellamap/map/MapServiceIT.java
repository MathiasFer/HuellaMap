package org.huellamap.map;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.huellamap.map.application.MapQueryService;
import org.huellamap.map.application.ReportProjectionService;
import org.huellamap.map.support.Events;
import org.huellamap.map.support.FixtureEvent;
import org.huellamap.map.support.IntegrationTestSupport;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

/** The whole service against real Kafka and PostGIS, through its public HTTP API. */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "huellamap.map.consumer.enabled=true",
        // Long enough to prove that events, not time, refresh the cache.
        "huellamap.map.cache.lifetime=10m"})
class MapServiceIT extends IntegrationTestSupport {
    private static final String ISOLATION = "map-it";
    private static final String TOPIC = topic(ISOLATION);
    private static final String GROUP = "map-service-" + ISOLATION;
    private static final int PARTITIONS = 3;
    private static final String QUITO = "west=-78.6&south=-0.35&east=-78.3&north=0";

    @Autowired
    private TestRestTemplate http;
    @Autowired
    private JdbcTemplate jdbc;
    @Autowired
    private MapQueryService queries;
    @Autowired
    private ReportProjectionService projection;

    @Autowired
    private org.springframework.kafka.config.KafkaListenerEndpointRegistry kafkaListeners;

    @DynamicPropertySource
    static void infrastructure(DynamicPropertyRegistry registry) {
        registerInfrastructure(registry, ISOLATION, PARTITIONS);
    }

    @BeforeEach
    @AfterEach
    void empty() {
        consumed();
        jdbc.execute("TRUNCATE map_report, quarantined_event");
        queries.invalidate();
    }

    private static void send(ObjectNode... events) {
        publishAll(TOPIC, java.util.Arrays.stream(events).map(Events::event).toList());
    }

    private static void consumed() {
        await().atMost(Duration.ofSeconds(60)).pollInterval(Duration.ofMillis(200))
                .until(() -> fullyConsumed(GROUP, TOPIC, PARTITIONS));
    }

    private JsonNode get(String path) {
        ResponseEntity<JsonNode> response = http.getForEntity("/api/map/" + path, JsonNode.class);
        assertThat(response.getStatusCode().value()).as(path + " " + response.getBody()).isEqualTo(200);
        return response.getBody();
    }

    private long total(String query) {
        return get("reports?" + QUITO + "&zoom=12" + query).get("total").asLong();
    }

    private static List<String> ids(JsonNode answer) {
        List<String> ids = new ArrayList<>();
        answer.get("groups").forEach(group -> group.get("reports").forEach(pin -> ids.add(pin.get("id").asText())));
        return ids;
    }

    /** 60 reports: 30 in one neighbourhood of Quito, 20 in Cumbayá, 4 in Tumbaco, 6 in Guayaquil. */
    private static List<ObjectNode> fixture() {
        List<ObjectNode> events = new ArrayList<>();
        for (int i = 0; i < 60; i++) {
            double latitude = i < 30 ? -0.181 : i < 50 ? -0.201 : i < 54 ? -0.213 : -2.171;
            double longitude = i < 30 ? -78.485 : i < 50 ? -78.431 : i < 54 ? -78.401 : -79.922;
            ObjectNode event = Events.created(new UUID(7, i), latitude, longitude + (i % 2) * 0.001);
            Events.report(event).put("type", i % 3 == 0 ? "FOUND" : "LOST").put("species", i % 5 == 0 ? "CAT" : "DOG")
                    .put("locality", i < 30 ? (i < 20 ? "La Mariscal" : "Quito") : i < 50 ? "Cumbayá" : "Otra")
                    .put("createdAt", i < 40 ? "2026-12-10T15:00:00Z" : "2026-11-10T15:00:00Z");
            events.add(event);
        }
        return events;
    }

    @Test
    void answersViewportsWithMarkersStacksAndClustersOverSixtyReports() {
        send(fixture().toArray(ObjectNode[]::new));
        consumed();

        assertThat(total("")).isEqualTo(54);
        assertThat(get("reports?west=-80&south=-2.3&east=-79.8&north=-2&zoom=12").get("total").asLong()).isEqualTo(6);
        assertThat(get("reports?west=-77&south=-2&east=-76&north=-1&zoom=10").get("groups")).isEmpty();
        assertThat(get("reports?west=-180&south=-85&east=180&north=85&zoom=2").get("total").asLong()).isEqualTo(60);

        JsonNode far = get("reports?" + QUITO + "&zoom=11");
        JsonNode near = get("reports?west=-78.49&south=-0.185&east=-78.48&north=-0.175&zoom=18");
        assertThat(far.get("groups").size()).isLessThan(5);
        assertThat(far.get("groups")).allSatisfy(group -> {
            assertThat(group.has("bounds")).isTrue();
            assertThat(group.get("reports")).isEmpty();
        });
        // Zoomed in, the two locations separate and each one lists its reports, newest first, up to 20.
        assertThat(near.get("groups")).hasSize(2).allSatisfy(group -> {
            assertThat(group.get("count").asLong()).isEqualTo(15);
            assertThat(group.has("bounds")).isFalse();
            assertThat(group.get("reports")).hasSize(15);
        });
        assertThat(far.get("basis").asText()).isEqualTo("ACTIVE_REPORTS");
        assertThat(far.get("approximateLocations").asBoolean()).isTrue();
    }

    @Test
    void filtersActiveReportsByTypeSpeciesAndPublicationDay() {
        send(fixture().toArray(ObjectNode[]::new));
        ObjectNode closedInPeriod = Events.created(new UUID(8, 1), -0.181, -78.485);
        send(closedInPeriod, Events.closed(new UUID(8, 1), 1, "CLOSED", "REUNITED"));
        consumed();

        assertThat(total("&type=FOUND")).isEqualTo(18);
        assertThat(total("&type=FOUND&type=LOST")).isEqualTo(54);
        assertThat(total("&type=FOUND&species=CAT")).isEqualTo(4);
        // Published in the period but closed since: the period never brings it back.
        assertThat(total("&publishedFrom=2026-12-01&publishedTo=2026-12-31")).isEqualTo(40);
        assertThat(total("&publishedTo=2026-11-30")).isEqualTo(14);
        // Days are Ecuador days: 03:00 UTC on the 11th is still the 10th there.
        ObjectNode late = Events.created(new UUID(8, 2), -0.181, -78.485);
        Events.report(late).put("createdAt", "2026-10-11T03:00:00Z");
        send(late);
        consumed();
        assertThat(total("&publishedFrom=2026-10-10&publishedTo=2026-10-10")).isEqualTo(1);
        assertThat(total("&publishedFrom=2026-10-11&publishedTo=2026-10-11")).isZero();
    }

    @Test
    void publishesDensityOnlyForGroupsOfFiveInCellsOfAtLeast500Metres() {
        send(fixture().toArray(ObjectNode[]::new));
        consumed();

        for (int zoom : new int[]{11, 14, 16}) {
            JsonNode density = get("density?west=-78.5&south=-0.22&east=-78.39&north=-0.17&zoom=" + zoom);
            assertThat(density.get("cellMeters").asLong()).isGreaterThanOrEqualTo(500);
            assertThat(density.get("minimumReports").asInt()).isEqualTo(5);
            assertThat(density.get("cells")).isNotEmpty().allSatisfy(cell ->
                    assertThat(cell.get("count").asLong()).isGreaterThanOrEqualTo(5));
            assertThat(density.get("topAreas").size()).isBetween(1, 5);
        }
        JsonNode density = get("density?west=-78.5&south=-0.22&east=-78.39&north=-0.17&zoom=14");
        assertThat(density.get("withheld").asBoolean()).as("Tumbaco has four reports").isTrue();
        assertThat(density.get("topAreas").get(0).get("locality").asText()).isEqualTo("La Mariscal");
        assertThat(density.toString()).doesNotContain("Otra").doesNotContain("\"id\"");

        // A viewport smaller than a cell gets the whole cell: it cannot isolate part of it.
        JsonNode slice = get("density?west=-78.4852&south=-0.1812&east=-78.4848&north=-0.1808&zoom=19");
        assertThat(slice.get("cells")).allSatisfy(cell -> {
            JsonNode bounds = cell.get("bounds");
            assertThat(bounds.get("east").asDouble() - bounds.get("west").asDouble()).isGreaterThan(0.0045);
        });
        assertThat(get("density?" + QUITO + "&zoom=12&species=CAT&type=FOUND").get("cells")).isEmpty();
    }

    @Test
    void catchesUpAfterTheConsumerStopsWithoutDuplicateProjectionRows() throws Exception {
        var listener = java.util.Objects.requireNonNull(kafkaListeners.getListenerContainer(
                org.huellamap.map.adapter.in.kafka.ReportEventListener.LISTENER_ID));
        var stopped = new java.util.concurrent.CountDownLatch(1);
        UUID id = UUID.randomUUID();
        try {
            listener.stop(stopped::countDown);
            assertThat(stopped.await(15, java.util.concurrent.TimeUnit.SECONDS)).isTrue();
            ObjectNode created = Events.created(id, -0.181, -78.485);
            send(created, created);
            assertThat(jdbc.queryForObject("SELECT count(*) FROM map_report WHERE report_id = ?", Integer.class, id))
                    .isZero();
            assertThat(total("")).isZero();
        } finally {
            listener.start();
        }
        consumed();
        assertThat(total("")).isEqualTo(1);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM map_report WHERE report_id = ?", Integer.class, id))
                .isEqualTo(1);
    }

    @Test
    void duplicatesAndOlderVersionsChangeNothingAndMovesAreFollowed() {
        UUID id = UUID.randomUUID();
        ObjectNode moved = Events.state(id, 2, "ReportUpdated", -2.171, -79.922);
        send(Events.created(id, -0.181, -78.485), moved, moved, Events.state(id, 1, "ReportUpdated", -0.181, -78.485),
                Events.created(id, -0.181, -78.485));
        consumed();
        assertThat(total("")).isZero();
        assertThat(ids(get("reports?west=-80&south=-2.3&east=-79.8&north=-2&zoom=12"))).containsExactly(id.toString());
        assertThat(jdbc.queryForObject("SELECT version FROM map_report WHERE report_id = ?", Long.class, id)).isEqualTo(2);
    }

    @Test
    void closedAndWithdrawnReportsKeepOnlyTheirIdAndVersion() {
        UUID closed = UUID.randomUUID();
        UUID withdrawn = UUID.randomUUID();
        UUID legacy = UUID.randomUUID();
        send(Events.created(closed, -0.181, -78.485), Events.created(withdrawn, -0.181, -78.485),
                Events.created(legacy, -0.181, -78.485));
        consumed();
        assertThat(total("")).isEqualTo(3);

        send(Events.closed(closed, 1, "CLOSED", "REUNITED"), Events.closed(withdrawn, 1, "REMOVED", "REMOVED"),
                Events.closedV1(legacy), Events.created(closed, -0.181, -78.485),
                Events.state(legacy, 1, "ReportUpdated", -0.181, -78.485));
        consumed();
        assertThat(total("")).isZero();
        assertThat(jdbc.queryForObject("""
                SELECT count(*) FROM map_report WHERE removed AND location IS NULL AND type IS NULL AND species IS NULL
                   AND locality IS NULL AND published_at IS NULL AND valid_until IS NULL""", Long.class)).isEqualTo(3);
    }

    @Test
    void expiredReportsDisappearWithoutAnEventAndAreThenErased() {
        UUID id = UUID.randomUUID();
        ObjectNode expired = Events.created(id, -0.181, -78.485);
        Events.report(expired).put("validUntil", Instant.now().minusSeconds(5).toString());
        ObjectNode withoutLocation = Events.created(UUID.randomUUID(), 0, 0);
        Events.report(withoutLocation).remove(List.of("latitude", "longitude"));
        send(expired, withoutLocation);
        consumed();
        assertThat(total("")).isZero();
        assertThat(get("reports?west=-180&south=-85&east=180&north=85&zoom=2").get("total").asLong()).isZero();

        assertThat(projection.removeExpired()).isEqualTo(1);
        assertThat(jdbc.queryForObject("SELECT removed AND location IS NULL FROM map_report WHERE report_id = ?",
                Boolean.class, id)).isTrue();

        // Renewed in Reports: a higher version brings it back.
        send(Events.state(id, 1, "ReportUpdated", -0.181, -78.485));
        consumed();
        assertThat(total("")).isEqualTo(1);
    }

    @Test
    void anHistoricalBackfillRebuildsTheMapInAnyOrderWithoutUndoingNewerChanges() {
        List<ObjectNode> snapshots = new ArrayList<>();
        for (int i = 0; i < 40; i++) {
            snapshots.add(Events.state(new UUID(9, i), 3, "ReportSnapshot", -0.181, -78.485));
        }
        ObjectNode imported = Events.state(new UUID(9, 40), 3, "ReportSnapshot", -0.181, -78.485);
        Events.report(imported).put("source", "IMPORTED");
        snapshots.add(imported);
        Collections.shuffle(snapshots, new java.util.Random(7));
        send(Events.closed(new UUID(9, 0), 4, "CLOSED", "REUNITED"));
        consumed();
        send(snapshots.toArray(ObjectNode[]::new));
        send(snapshots.toArray(ObjectNode[]::new));
        consumed();
        assertThat(total("")).isEqualTo(40);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM map_report WHERE source IS NOT NULL", Long.class)).isZero();
    }

    @Test
    void aBrokenEventIsQuarantinedWithoutItsContentAndDoesNotStopTheNextOne() {
        UUID id = UUID.randomUUID();
        ObjectNode broken = Events.created(id, -0.181, -78.485);
        // The point keeps this value from matching the random hash, the identifiers or the time by chance.
        Events.report(broken).put("latitude", 987654.25);
        send(broken, Events.state(id, 1, "ReportUpdated", -0.181, -78.485));
        consumed();
        assertThat(total("")).isEqualTo(1);
        Map<String, Object> row = jdbc.queryForMap("SELECT * FROM quarantined_event");
        assertThat(row).containsEntry("reason_code", "INVALID_SNAPSHOT").containsEntry("report_id", id);
        assertThat(row.toString()).doesNotContain("0999999999").doesNotContain("987654.25");
    }

    @Test
    void theSecondIdenticalQueryComesFromTheCacheUntilAReportChanges() {
        send(Events.created(UUID.randomUUID(), -0.181, -78.485));
        consumed();
        long hits = queries.cache().stats().hitCount();
        long misses = queries.cache().stats().missCount();
        ResponseEntity<String> first = http.getForEntity("/api/map/reports?" + QUITO + "&zoom=12", String.class);
        ResponseEntity<String> second = http.getForEntity("/api/map/reports?" + QUITO + "&zoom=12", String.class);
        assertThat(second.getBody()).isEqualTo(first.getBody());
        assertThat(queries.cache().stats().hitCount() - hits).isEqualTo(1);
        assertThat(queries.cache().stats().missCount() - misses).isEqualTo(1);

        HttpHeaders headers = new HttpHeaders();
        headers.setIfNoneMatch(first.getHeaders().getETag());
        assertThat(first.getHeaders().getCacheControl()).contains("no-cache");
        ResponseEntity<String> unchanged = http.exchange("/api/map/reports?" + QUITO + "&zoom=12", HttpMethod.GET,
                new HttpEntity<>(headers), String.class);
        assertThat(unchanged.getStatusCode().value()).isEqualTo(304);
        assertThat(unchanged.getBody()).isNull();

        send(Events.created(UUID.randomUUID(), -0.181, -78.485));
        consumed();
        assertThat(total("")).isEqualTo(2);
        assertThat(http.exchange("/api/map/reports?" + QUITO + "&zoom=12", HttpMethod.GET, new HttpEntity<>(headers),
                String.class).getStatusCode().value()).isEqualTo(200);
    }

    @Test
    void aNewReportIsVisibleWithinFiveSecondsAtTheP95Of100Events() {
        Map<String, Long> sentAt = new HashMap<>();
        List<Long> latencies = new ArrayList<>();
        // Ten bursts of ten, so that each report is timed from its own publication.
        for (int burst = 0; burst < 10; burst++) {
            List<FixtureEvent> events = new ArrayList<>();
            for (int i = 0; i < 10; i++) {
                UUID id = UUID.randomUUID();
                // A separate location for each one keeps its id listed at this zoom.
                events.add(Events.event(Events.created(id, -0.30 + burst * 0.01, -78.55 + i * 0.01)));
                sentAt.put(id.toString(), System.nanoTime());
            }
            publishAll(TOPIC, events);
            await().atMost(Duration.ofSeconds(20)).pollInterval(Duration.ofMillis(50)).until(() -> {
                for (String id : ids(get("reports?" + QUITO + "&zoom=14"))) {
                    Long start = sentAt.remove(id);
                    if (start != null) {
                        latencies.add((System.nanoTime() - start) / 1_000_000);
                    }
                }
                return sentAt.isEmpty();
            });
        }
        Collections.sort(latencies);
        assertThat(latencies).hasSize(100);
        System.out.printf("map-latency-ms p50=%d p95=%d max=%d%n", latencies.get(49), latencies.get(94), latencies.get(99));
        assertThat(latencies.get(94)).isLessThan(5_000);
    }

    @Test
    void exposesOnlyPublicFieldsAnonymouslyAndRejectsEverythingElse() {
        send(Events.created(UUID.randomUUID(), -0.180712, -78.485444));
        consumed();
        JsonNode answer = get("reports?west=-78.5&south=-0.2&east=-78.47&north=-0.17&zoom=16");
        JsonNode group = answer.get("groups").get(0);
        assertThat(group.get("latitude").asDouble()).isEqualTo(-0.181);
        assertThat(group.get("longitude").asDouble()).isEqualTo(-78.485);
        List<String> fields = new ArrayList<>();
        group.get("reports").get(0).fieldNames().forEachRemaining(fields::add);
        assertThat(fields).containsExactlyInAnyOrder("id", "type", "species", "locality", "publishedAt");

        assertStatus("/api/map/reports", 400);
        assertStatus("/api/map/reports?" + QUITO + "&zoom=99", 400);
        assertStatus("/api/map/reports?" + QUITO + "&zoom=19", 400);
        assertStatus("/api/map/reports?" + QUITO + "&zoom=12&type=UNKNOWN", 400);
        assertStatus("/api/map/reports?" + QUITO + "&zoom=12&type=", 200);
        assertStatus("/api/map/reports?" + QUITO + "&zoom=12&publishedFrom=ayer", 400);
        assertStatus("/api/map/reports?" + QUITO + "&zoom=12&publishedFrom=2026-12-02&publishedTo=2026-12-01", 400);
        assertStatus("/api/map/reports?" + QUITO + "&zoom=12&source=IMPORTED", 400);
        assertStatus("/api/map/density?" + QUITO + "&zoom=12&source=IMPORTED", 400);
        assertStatus("/api/map/other", 401);
        assertStatus("/actuator/metrics", 401);
        assertStatus("/actuator/prometheus", 401);
        assertStatus("/actuator/health/readiness", 200);
        assertStatus("/actuator/health/consumer", 200);
        assertThat(http.postForEntity("/api/map/reports", "{}", String.class).getStatusCode().value()).isEqualTo(401);
        HttpHeaders forged = new HttpHeaders();
        forged.setBearerAuth("not-a-token");
        assertThat(http.exchange("/api/map/reports?" + QUITO + "&zoom=12", HttpMethod.GET, new HttpEntity<>(forged),
                String.class).getStatusCode().value()).isEqualTo(401);
        assertThat(http.getForObject("/v3/api-docs", String.class)).contains("/api/map/reports", "/api/map/density",
                "publishedFrom", "west");
    }

    private void assertStatus(String path, int status) {
        ResponseEntity<String> response = http.getForEntity(path, String.class);
        assertThat(response.getStatusCode().value()).as(path + " " + response.getBody()).isEqualTo(status);
    }
}
