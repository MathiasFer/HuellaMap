package org.huellamap.analytics;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.micrometer.core.instrument.MeterRegistry;
import org.huellamap.analytics.adapter.in.kafka.ReportEventListener;
import org.huellamap.analytics.application.port.in.QueryIndicatorsUseCase;
import org.huellamap.analytics.domain.indicator.Granularity;
import org.huellamap.analytics.domain.indicator.IndicatorQuery;
import org.huellamap.analytics.domain.indicator.Indicators.Published;
import org.huellamap.analytics.support.Events;
import org.huellamap.analytics.support.Events.ReportState;
import org.huellamap.analytics.support.FixtureEvent;
import org.huellamap.analytics.support.IntegrationTestSupport;
import org.huellamap.analytics.support.ReportHistory;
import org.huellamap.analytics.support.ReportHistory.Truth;
import org.junit.jupiter.api.MethodOrderer;
import org.junit.jupiter.api.Order;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestMethodOrder;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.listener.MessageListenerContainer;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.util.AbstractMap;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * End to end over real Kafka 3.9 and PostgreSQL: events published to the topic, consumed by the
 * {@code analytics-service} listener, projected, and read back through the REST API. Expected
 * figures, including which ones privacy withholds, come from {@link ReportHistory}, computed
 * independently of the production SQL and policy. Methods run in order because each one builds on
 * the log the previous ones produced.
 */
@SpringBootTest(properties = "huellamap.analytics.consumer.enabled=true")
@AutoConfigureMockMvc
@ExtendWith(OutputCaptureExtension.class)
@TestMethodOrder(MethodOrderer.OrderAnnotation.class)
class ReportProjectionIT extends IntegrationTestSupport {
    private static final String ISOLATION = "projection";
    private static final int PARTITIONS = 3;
    private static final int K = 5;
    private static final String TOPIC = topic(ISOLATION);
    private static final String GROUP = "analytics-service-" + ISOLATION;
    private static final LocalDate FROM = LocalDate.of(2026, 9, 1);
    private static final LocalDate TO = LocalDate.of(2026, 12, 31);
    private static final ReportHistory HISTORY = ReportHistory.generate(150, 40, 4242L);
    private static final Duration CONSUMED = Duration.ofSeconds(90);
    private static final String SENSITIVE = "dato-sensible-7f3a91";

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        registerInfrastructure(registry, ISOLATION, PARTITIONS);
    }

    @Autowired
    private MockMvc mvc;
    @Autowired
    private JdbcTemplate jdbc;
    @Autowired
    private QueryIndicatorsUseCase indicators;
    @Autowired
    private KafkaListenerEndpointRegistry listeners;
    @Autowired
    private MeterRegistry meters;

    private static MockHttpServletRequestBuilder as(String role, MockHttpServletRequestBuilder request) {
        return request.with(jwt().authorities(new SimpleGrantedAuthority("ROLE_" + role)));
    }

    private JsonNode call(MockHttpServletRequestBuilder request) throws Exception {
        String body = mvc.perform(request).andExpect(status().isOk()).andReturn().getResponse()
                .getContentAsString(StandardCharsets.UTF_8);
        return Events.JSON.readTree(body);
    }

    private JsonNode indicator(String path, String... params) throws Exception {
        return indicatorAs("ORGANIZATION", path, params);
    }

    private JsonNode indicatorAs(String role, String path, String... params) throws Exception {
        MockHttpServletRequestBuilder request = get("/api/analytics/reports/" + path)
                .param("from", FROM.toString()).param("to", TO.toString());
        for (int i = 0; i < params.length; i += 2) {
            if (params[i + 1] != null) {
                request.param(params[i], params[i + 1]);
            }
        }
        return call(as(role, request));
    }

    private static void awaitConsumed() {
        await().atMost(CONSUMED).pollInterval(Duration.ofMillis(250))
                .until(() -> fullyConsumed(GROUP, TOPIC, PARTITIONS));
    }

    /** What must not change: privacy decision and figures (not processing times or offsets). */
    private static List<Object> stableDashboard(QueryIndicatorsUseCase source) {
        Published<?> published = source.dashboard(new IndicatorQuery(FROM, TO, null, null, null), Granularity.MONTH);
        return Arrays.asList(published.privacy(), published.data());
    }

    @Test
    @Order(100)
    void snapshotReplayAfterInboxExpiryPreservesNewerFacts() {
        UUID report = UUID.randomUUID();
        UUID snapshotId = UUID.randomUUID();
        Instant created = Instant.parse("2026-12-10T15:00:00Z");
        var state = new ReportState("LOST", "DOG", "MALE", "Pequeño", "Adulto", "Conocoto", "PUBLISHED",
                created, created.plus(Duration.ofDays(1)), created);
        var snapshot = Events.v2Report(snapshotId, "ReportSnapshot", report, 1, state);
        var newer = Events.v2Report(UUID.randomUUID(), "ReportUpdated", report, 2, state.with("species", "CAT"));
        publish(TOPIC, null, snapshot.key(), snapshot.json());
        publish(TOPIC, null, newer.key(), newer.json());
        awaitConsumed();
        jdbc.update("DELETE FROM processed_event WHERE event_id = ?", snapshotId);
        publish(TOPIC, null, snapshot.key(), snapshot.json());
        awaitConsumed();
        assertThat(jdbc.queryForObject("SELECT species FROM report_fact WHERE report_id = ?", String.class, report))
                .isEqualTo("CAT");
        assertThat(jdbc.queryForObject("SELECT attributes_version FROM report_fact WHERE report_id = ?", Long.class, report))
                .isEqualTo(2L);
    }

    @Test
    void verifiesAllBrokerPartitionsAndDistrustsCoverageAfterAHistoryUpgrade() throws Exception {
        String source = "hm42-boundary-" + UUID.randomUUID();
        createTopic(source, 2);
        var event = Events.v1Closed(UUID.randomUUID(), UUID.randomUUID(), "REUNITED");
        publish(source, 0, event.key(), event.json());
        publish(source, 1, event.key(), event.json());
        try (var admin = org.apache.kafka.clients.admin.Admin.create(
                java.util.Map.of("bootstrap.servers", KAFKA.getBootstrapServers()))) {
            var boundary = new org.huellamap.analytics.adapter.in.kafka.KafkaHistoryBoundary(admin, source);
            var first = new org.huellamap.analytics.domain.indicator.Indicators.PartitionCoverage(source, 0, 0, 0, true);
            var second = new org.huellamap.analytics.domain.indicator.Indicators.PartitionCoverage(source, 1, 0, 0, true);
            assertThat(boundary.verified(List.of(first))).isFalse();
            assertThat(boundary.verified(List.of(first, second))).isTrue();
            publish(source, 1, event.key(), event.json());
            assertThat(boundary.verified(List.of(first, second))).isFalse();
        }

        String database = createDatabase("hm42_upgrade");
        var migration = org.flywaydb.core.Flyway.configure()
                .dataSource(jdbcUrl(database), POSTGRES.getUsername(), POSTGRES.getPassword());
        migration.target("1").load().migrate();
        try (var connection = java.sql.DriverManager.getConnection(jdbcUrl(database),
                POSTGRES.getUsername(), POSTGRES.getPassword()); var sql = connection.createStatement()) {
            sql.execute("INSERT INTO source_coverage (topic, partition_no, first_offset, last_offset) "
                    + "VALUES ('legacy', 0, 0, 10)");
            migration.target("2").load().migrate();
            try (var row = sql.executeQuery("SELECT history_gap, last_offset FROM source_coverage WHERE topic = 'legacy'")) {
                assertThat(row.next()).isTrue();
                assertThat(row.getBoolean("history_gap")).isTrue();
                assertThat(row.getLong("last_offset")).isEqualTo(10);
            }
        }
    }

    @Autowired
    private org.huellamap.analytics.adapter.in.kafka.KafkaEventLogReader eventLog;

    @Test
    void brokerRetentionMakesAnOldOffsetUnavailableEvenWhenTheNextRecordIsRetained() throws Exception {
        String topic = "expired-history-" + UUID.randomUUID();
        createTopic(topic, 1);
        UUID report = UUID.randomUUID();
        var historical = Events.v1Closed(UUID.randomUUID(), report, "REUNITED");
        publish(topic, 0, historical.key(), historical.json());
        publish(topic, 0, historical.key(), historical.json());
        var partition = new org.apache.kafka.common.TopicPartition(topic, 0);
        try (var admin = org.apache.kafka.clients.admin.Admin.create(
                java.util.Map.of("bootstrap.servers", KAFKA.getBootstrapServers()))) {
            admin.deleteRecords(java.util.Map.of(partition,
                    org.apache.kafka.clients.admin.RecordsToDelete.beforeOffset(1)))
                    .all().get(15, java.util.concurrent.TimeUnit.SECONDS);
        }
        org.junit.jupiter.api.Assertions.assertThrows(
                org.huellamap.analytics.application.port.out.EventLogReader.NotRetainedException.class,
                () -> eventLog.read(new org.huellamap.analytics.application.SourcePosition(topic, 0, 0)));
        assertThat(eventLog.read(new org.huellamap.analytics.application.SourcePosition(topic, 0, 1)).event())
                .isNotNull();
    }

    @Test
    void coverageDoesNotBecomeCompleteAfterAnOffsetGapOrSnapshotReplay() {
        var coverage = new org.huellamap.analytics.adapter.out.persistence.JdbcSourceCoverage(jdbc);
        String topic = "coverage-test-" + UUID.randomUUID();
        try {
            for (long offset : new long[]{0, 1, 7, 2, 7, 8}) {
                coverage.advance(new org.huellamap.analytics.application.SourcePosition(topic, 0, offset));
            }
            coverage.advance(new org.huellamap.analytics.application.SourcePosition(topic, 1, 5));
            assertThat(jdbc.queryForObject(
                    "SELECT bool_and(history_gap) FROM source_coverage WHERE topic = ?", Boolean.class, topic))
                    .isTrue();
        } finally {
            jdbc.update("DELETE FROM source_coverage WHERE topic = ?", topic);
        }
    }

    @Test
    @Order(1)
    void figuresOfAHistoryOfMoreThanOneHundredEventsMatchTheExpectedValues() throws Exception {
        assertThat(HISTORY.events()).hasSizeGreaterThanOrEqualTo(100);
        assertThat(HISTORY.truths().stream().map(Truth::locality).filter(Objects::nonNull).distinct())
                .hasSizeGreaterThanOrEqualTo(3);
        publishAll(TOPIC, HISTORY.events());
        awaitConsumed();
        Instant now = Instant.now();
        List<Truth> cohort = HISTORY.cohort(FROM, TO, t -> true);
        assertThat(HISTORY.allowed(FROM, TO, null, null, null, K)).isTrue();

        JsonNode summary = indicator("summary");
        assertThat(summary.get("notice").asText()).contains("No son estadísticas completas",
                "no establecen relaciones causales", "esquema 1", "esquema 2", "dataStatus");
        assertThat(summary.at("/privacy/suppressed").asBoolean()).isFalse();
        assertThat(summary.at("/privacy/minimumGroupSize").asInt()).isEqualTo(K);
        assertThat(summary.at("/dataStatus/complete").asBoolean()).isTrue();
        assertThat(summary.at("/dataStatus/warnings").toString()).contains("esquema 1");
        JsonNode data = summary.get("data");
        assertThat(data.get("totalReports").asLong()).isEqualTo(cohort.size());

        Map<String, Long> statuses = ReportHistory.countBy(cohort, t -> ReportHistory.statusBucket(t, now));
        List<Long> status = ReportHistory.publish(List.of(statuses.getOrDefault("ACTIVE", 0L),
                statuses.getOrDefault("EXPIRED_WITHOUT_CLOSURE", 0L), statuses.getOrDefault("VALIDITY_UNKNOWN", 0L),
                statuses.getOrDefault("CLOSED", 0L)), K);
        assertThat(Arrays.asList(nullable(data.at("/status/active")), nullable(data.at("/status/expiredWithoutClosure")),
                nullable(data.at("/status/validityUnknown")), nullable(data.at("/status/closed")))).isEqualTo(status);

        Map<String, Long> reasonCounts = ReportHistory.countBy(
                cohort.stream().filter(t -> t.status().equals("CLOSED")).toList(), Truth::reason);
        List<String> reasonKeys = List.of("REUNITED", "ADOPTED", "EXPIRED", "UNKNOWN");
        List<Long> reasons = ReportHistory.publishUnder(status.get(3), reasonKeys.stream()
                .map(key -> reasonCounts.getOrDefault(key, 0L)).toList(), K);
        Map<String, Long> expectedReasons = new LinkedHashMap<>();
        for (int i = 0; i < reasonKeys.size(); i++) {
            expectedReasons.put(reasonKeys.get(i), reasons.get(i));
        }
        assertThat(nullableMap(data.get("closuresByReason"))).isEqualTo(expectedReasons);

        long removed = HISTORY.removed(FROM, TO, t -> true);
        assertThat(removed).isPositive();
        assertThat(nullable(data.get("removedByModeration"))).isEqualTo(removed >= K ? removed : null);

        Long declared = reasons.get(0) == null || reasons.get(1) == null ? null : reasons.get(0) + reasons.get(1);
        assertThat(nullable(data.at("/declaredResolution/count"))).isEqualTo(declared);
        if (declared != null) {
            assertThat(data.at("/declaredResolution/rate").asDouble())
                    .isEqualTo(Math.round(((double) declared / cohort.size()) * 10000) / 10000.0);
        }
        long allDeclared = cohort.stream().filter(ReportHistory::declaredResolution).count();
        List<Double> hours = ReportHistory.resolutionHours(cohort);
        assertThat(hours).hasSizeGreaterThanOrEqualTo(K);
        List<Long> split = ReportHistory.publishUnder(declared,
                List.of((long) hours.size(), allDeclared - hours.size()), K);
        assertThat(nullable(data.at("/resolutionTime/sampleSize"))).isEqualTo(split.get(0));
        assertThat(nullable(data.at("/resolutionTime/resolutionsWithoutTime"))).isEqualTo(split.get(1));
        assertThat(data.at("/resolutionTime/medianHours").asDouble()).isEqualTo(ReportHistory.percentile(hours, 0.5));
        assertThat(data.at("/resolutionTime/p90Hours").asDouble()).isEqualTo(ReportHistory.percentile(hours, 0.9));
        assertThat(data.at("/dataQuality/fullDataReports").asLong()).isEqualTo(150);
        assertThat(data.at("/dataQuality/minimalDataReports").asLong()).isEqualTo(40);
        assertThat(data.at("/dataQuality/unclassifiedReports").asLong()).isZero();
        assertThat(data.at("/dataQuality/openQuarantine").asLong()).isZero();
        assertThat(data.at("/dataQuality/historyFromBeginning").asBoolean()).isTrue();

        assertThat(buckets(indicator("distribution", "dimension", "SPECIES")))
                .isEqualTo(ReportHistory.publishedBuckets(ReportHistory.countBy(cohort, Truth::species), K));
        assertThat(buckets(indicator("distribution", "dimension", "TYPE")))
                .isEqualTo(ReportHistory.publishedBuckets(ReportHistory.countBy(cohort, Truth::type), K));
        assertThat(buckets(indicator("distribution", "dimension", "SIZE")))
                .isEqualTo(ReportHistory.publishedBuckets(ReportHistory.countBy(cohort, Truth::size), K));
        Map<String, Long> localities = ReportHistory.localities(cohort, K);
        assertThat(localities).containsKey("OTHER_LOCALITIES").containsKey("UNKNOWN");
        JsonNode localityDistribution = indicator("distribution", "dimension", "LOCALITY");
        assertThat(buckets(localityDistribution)).isEqualTo(ReportHistory.publishedBuckets(localities, K));
        assertThat(localityDistribution.toString()).as("small localities are never named").doesNotContain("Tumbaco");
        assertThat(localityDistribution.at("/data/total").asLong()).isEqualTo(cohort.size());

        JsonNode trend = indicator("trend", "granularity", "MONTH").get("data");
        Map<LocalDate, Long> created = ReportHistory.createdPerMonth(cohort);
        Map<LocalDate, Long> resolutions = ReportHistory.resolutionsPerMonth(cohort);
        List<LocalDate> months = List.of(FROM, FROM.plusMonths(1), FROM.plusMonths(2), FROM.plusMonths(3));
        List<Long> expectedCreated = ReportHistory.publish(
                months.stream().map(m -> created.getOrDefault(m, 0L)).toList(), K);
        List<Long> expectedResolved = ReportHistory.publishUnder(split.get(0),
                months.stream().map(m -> resolutions.getOrDefault(m, 0L)).toList(), K);
        List<Long> apiCreated = new ArrayList<>();
        List<Long> apiResolved = new ArrayList<>();
        trend.get("points").forEach(point -> {
            apiCreated.add(nullable(point.get("created")));
            apiResolved.add(nullable(point.get("declaredResolutions")));
        });
        assertThat(apiCreated).isEqualTo(expectedCreated);
        assertThat(apiResolved).isEqualTo(expectedResolved);
        assertThat(nullable(trend.get("resolutionsWithoutTime"))).isEqualTo(split.get(1));
    }

    @Test
    @Order(2)
    void everyFilterCombinationIsPublishedOnlyWhenNoDifferenceCanIsolateFewerThanKReports() throws Exception {
        String[] types = {null, "LOST", "FOUND", "SIGHTED", "ADOPTION"};
        String[] species = {null, "DOG", "CAT", "OTHER"};
        List<String> localities = new ArrayList<>(ReportHistory.LOCALITIES);
        localities.add(0, null);
        localities.add(ReportHistory.SMALL_LOCALITY);
        int published = 0;
        int suppressedDespiteLargeCohort = 0;
        for (String type : types) {
            for (String sp : species) {
                for (String locality : localities) {
                    boolean allowed = HISTORY.allowed(FROM, TO, type, sp, locality, K);
                    JsonNode response = indicator("summary", "type", type, "species", sp, "locality", locality);
                    String combination = type + "/" + sp + "/" + locality;
                    assertThat(response.at("/privacy/suppressed").asBoolean()).as(combination).isEqualTo(!allowed);
                    long cohort = HISTORY.cohort(FROM, TO, ReportHistory.filter(type, sp, locality)).size();
                    if (allowed) {
                        published++;
                        assertThat(response.at("/data/totalReports").asLong()).as(combination).isEqualTo(cohort);
                    } else {
                        assertThat(response.get("data").isNull()).as(combination).isTrue();
                        assertThat(response.toString()).as("no size is disclosed").doesNotContain("totalReports");
                        if (cohort >= K) {
                            suppressedDespiteLargeCohort++;
                        }
                    }
                }
            }
        }
        assertThat(published).as("filtered queries that are safe are published").isGreaterThan(1);
        assertThat(suppressedDespiteLargeCohort).as("the difference rule, not only the cohort size").isPositive();
    }

    @Test
    @Order(3)
    void everyRoleReceivesTheSameFigures() throws Exception {
        for (String path : List.of("summary", "trend", "dashboard")) {
            JsonNode expected = indicatorAs("ADMIN", path);
            assertThat(expected.at("/privacy/suppressed").asBoolean()).isFalse();
            for (String role : List.of("USER", "ORGANIZATION")) {
                JsonNode response = indicatorAs(role, path);
                assertThat(response.get("data")).as(role + " " + path).isEqualTo(expected.get("data"));
                assertThat(response.get("privacy")).isEqualTo(expected.get("privacy"));
            }
        }
    }

    @Test
    @Order(3)
    void aSmallLocalityIsSuppressedForEveryRoleAndEveryEndpoint() throws Exception {
        assertThat(HISTORY.cohort(FROM, TO, ReportHistory.filter(null, null, "Tumbaco"))).hasSizeLessThan(K);
        for (String role : List.of("USER", "ORGANIZATION", "ADMIN")) {
            for (String path : List.of("summary", "trend", "dashboard")) {
                JsonNode response = indicatorAs(role, path, "locality", "tumbaco");
                assertThat(response.at("/privacy/suppressed").asBoolean()).as(role + " " + path).isTrue();
                assertThat(response.get("data").isNull()).isTrue();
            }
            JsonNode distribution = indicatorAs(role, "distribution", "dimension", "STATUS", "locality", "TUMBACO",
                    "species", "DOG");
            assertThat(distribution.at("/privacy/suppressed").asBoolean()).isTrue();
        }
    }

    @Test
    @Order(4)
    void duplicatesAndOlderVersionsDoNotChangeAnyFigure() {
        List<Object> before = stableDashboard(indicators);
        double duplicatesBefore = counter("DUPLICATE");
        double staleBefore = counter("STALE");

        publishAll(TOPIC, HISTORY.noise());
        awaitConsumed();

        assertThat(stableDashboard(indicators)).isEqualTo(before);
        assertThat(counter("DUPLICATE")).isGreaterThan(duplicatesBefore);
        assertThat(counter("STALE")).isGreaterThan(staleBefore);
    }

    @Test
    @Order(5)
    void redeliveryOfEverythingAfterLostOffsetCommitsChangesNothing() {
        List<Object> before = stableDashboard(indicators);
        Integer inboxBefore = jdbc.queryForObject("SELECT count(*) FROM processed_event", Integer.class);
        MessageListenerContainer container = listeners.getListenerContainer(ReportEventListener.LISTENER_ID);
        container.stop();
        await().atMost(Duration.ofSeconds(30)).until(() -> !container.isRunning());

        rewindGroup(GROUP, TOPIC, PARTITIONS);
        double duplicatesBefore = counter("DUPLICATE");
        container.start();
        awaitConsumed();

        // Every record was already recorded in the inbox (live ones and noise alike).
        assertThat(counter("DUPLICATE") - duplicatesBefore)
                .isEqualTo((double) (HISTORY.events().size() + HISTORY.noise().size()));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM processed_event", Integer.class)).isEqualTo(inboxBefore);
        assertThat(stableDashboard(indicators)).isEqualTo(before);
    }

    @Test
    @Order(6)
    void aNewReportIsReflectedWithinTenSeconds() throws Exception {
        long before = indicator("summary").at("/data/totalReports").asLong();
        UUID report = UUID.randomUUID();
        Instant created = Instant.parse("2026-12-10T15:00:00Z");
        Instant start = Instant.now();
        publish(TOPIC, null, report.toString(), Events.v2Report(UUID.randomUUID(), "ReportCreated", report, 0,
                new ReportState("LOST", "CAT", "MALE", "Pequeño", "Cachorro", "Conocoto", "PUBLISHED", created,
                        ReportHistory.FUTURE, created)).json());

        await().atMost(Duration.ofSeconds(10)).pollInterval(Duration.ofMillis(200))
                .until(() -> indicator("summary").at("/data/totalReports").asLong() == before + 1);
        assertThat(Duration.between(start, Instant.now())).isLessThan(Duration.ofSeconds(10));
    }

    @Test
    @Order(7)
    void rejectedEventsAreQuarantinedWithoutBodiesOrLogsAndRepairedOnlyWhenVerified(CapturedOutput output)
            throws Exception {
        UUID report = UUID.randomUUID();
        Instant created = Instant.parse("2026-12-11T15:00:00Z");
        ReportState state = new ReportState("FOUND", "DOG", "FEMALE", "Grande", "Adulto", "Cumbayá", "PUBLISHED",
                created, ReportHistory.FUTURE, created);
        publish(TOPIC, 0, report.toString(), Events.v2Report(UUID.randomUUID(), "ReportCreated", report, 0, state).json());
        publish(TOPIC, 0, report.toString(), Events.v2Closed(UUID.randomUUID(), report, 1, "REUNITED").json());
        // Same version, other reason: contradicts what is projected.
        long conflictOffset = publish(TOPIC, 0, report.toString(),
                Events.v2Closed(UUID.randomUUID(), report, 1, "EXPIRED").json());
        // Invalid species carrying a synthetic sensitive value; then malformed JSON carrying it too.
        ObjectNode invalid = (ObjectNode) Events.JSON.readTree(
                Events.v2Report(UUID.randomUUID(), "ReportCreated", UUID.randomUUID(), 0, state).json());
        ((ObjectNode) invalid.get("payload").get("report")).put("species", "PARROT-" + SENSITIVE);
        FixtureEvent invalidEvent = Events.event(invalid);
        publish(TOPIC, 0, invalidEvent.key(), invalidEvent.json());
        publish(TOPIC, 0, UUID.randomUUID().toString(),
                "{\"eventId\": \"" + SENSITIVE + "\", \"payload\": {" + SENSITIVE);
        UUID after = UUID.randomUUID();
        publish(TOPIC, 0, after.toString(), Events.v2Report(UUID.randomUUID(), "ReportCreated", after, 0,
                state.with("species", "CAT")).json());
        awaitConsumed();

        assertThat(output.getAll()).as("no payload fragment reaches the logs").doesNotContain(SENSITIVE, "PARROT");
        assertThat(jdbc.queryForObject("SELECT closure_reason FROM report_fact WHERE report_id = ?", String.class, report))
                .isEqualTo("REUNITED");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM report_fact WHERE report_id = ?", Integer.class, after))
                .as("events after the invalid ones are processed").isEqualTo(1);
        String listing = mvc.perform(as("ADMIN", get("/api/analytics/admin/quarantine"))).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8);
        assertThat(listing).contains("CONFLICT", "INVALID_FIELD", "INVALID_JSON")
                .doesNotContain(Events.PUBLISHER, "Perrita", "PARROT", SENSITIVE, "-78.485", "0999999999");
        Map<String, JsonNode> entries = new HashMap<>();
        Events.JSON.readTree(listing).forEach(entry -> entries.put(entry.get("reasonCode").asText(), entry));
        JsonNode conflict = entries.get("CONFLICT");
        assertThat(conflict.get("payloadSha256").asText()).as("conflicts keep their fingerprint").hasSize(64);
        assertThat(conflict.get("aggregateVersion").asLong()).isEqualTo(1);
        assertThat(conflict.get("reportId").asText()).isEqualTo(report.toString());
        assertThat(conflict.get("offset").asLong()).isEqualTo(conflictOffset);
        assertThat(entries.get("INVALID_JSON").get("eventId").isNull()).as("a non-UUID eventId is never kept").isTrue();
        JsonNode incomplete = indicator("summary");
        assertThat(incomplete.at("/dataStatus/currentIntegrity").asBoolean()).isFalse();
        assertThat(incomplete.at("/dataStatus/complete").asBoolean()).as("not presented as complete").isFalse();
        assertThat(incomplete.at("/dataStatus/openQuarantine").asLong()).isEqualTo(3);

        // The invalid bytes in Kafka cannot change: they stay rejected, then an administrator discards them.
        for (String reason : List.of("INVALID_FIELD", "INVALID_JSON")) {
            long id = entries.get(reason).get("id").asLong();
            assertThat(retryStatus(id)).isEqualTo("STILL_REJECTED");
            assertThat(call(as("ADMIN", post("/api/analytics/admin/quarantine/{id}/discard", id)
                    .contentType(MediaType.APPLICATION_JSON).content("{\"note\":\"Evento no válido\"}")))
                    .get("status").asText()).isEqualTo("DISCARDED");
        }

        // Entries whose stored fingerprint does not match what Kafka holds are never reprocessed.
        long conflictId = conflict.get("id").asLong();
        long mismatched = insertEntry(conflictOffset, "f".repeat(64));
        long expired = insertEntry(1_000_000, conflict.get("payloadSha256").asText());
        long unverifiable = insertEntry(conflictOffset - 1, null);
        assertThat(retryStatus(mismatched)).isEqualTo("HASH_MISMATCH");
        assertThat(retryStatus(expired)).isEqualTo("NOT_RETAINED");
        assertThat(retryStatus(unverifiable)).isEqualTo("UNVERIFIABLE");
        for (long id : List.of(mismatched, expired, unverifiable)) {
            call(as("ADMIN", post("/api/analytics/admin/quarantine/{id}/discard", id)));
        }

        // The conflict is still a conflict until Reports publishes a newer version.
        assertThat(retryStatus(conflictId)).isEqualTo("STILL_REJECTED");
        publish(TOPIC, 0, report.toString(), Events.v2Closed(UUID.randomUUID(), report, 2, "ADOPTED").json());
        awaitConsumed();
        JsonNode reprocessed = call(as("ADMIN", post("/api/analytics/admin/quarantine/{id}/retry", conflictId)));
        assertThat(reprocessed.get("status").asText()).isEqualTo("REPROCESSED");
        assertThat(reprocessed.get("outcome").asText()).isEqualTo("STALE");
        assertThat(jdbc.queryForObject("SELECT closure_reason FROM report_fact WHERE report_id = ?", String.class, report))
                .isEqualTo("ADOPTED");
        mvc.perform(as("ADMIN", post("/api/analytics/admin/quarantine/{id}/retry", conflictId)))
                .andExpect(status().isConflict());
        mvc.perform(as("ADMIN", post("/api/analytics/admin/quarantine/{id}/retry", 999_999)))
                .andExpect(status().isNotFound());
        assertThat(indicator("summary").at("/dataStatus/complete").asBoolean()).isTrue();
    }

    @Test
    @Order(8)
    void noPersonalOrDescriptiveDataIsStoredOrReturned() throws Exception {
        List<String> columns = jdbc.queryForList(
                "SELECT table_name || '.' || column_name FROM information_schema.columns WHERE table_schema = 'public'"
                        + " AND table_name <> 'flyway_schema_history'", String.class);
        assertThat(columns).isNotEmpty().noneMatch(column -> column.matches(
                ".*(publisher|actor|user|description|breed|color|latitude|longitude|image|payload_body|email|phone).*"));
        String stored = String.join("\n", jdbc.queryForList(
                "SELECT row_to_json(f)::text FROM report_fact f UNION ALL SELECT row_to_json(p)::text FROM processed_event p"
                        + " UNION ALL SELECT row_to_json(q)::text FROM quarantined_event q", String.class));
        assertThat(stored).isNotBlank()
                .doesNotContain(Events.PUBLISHER, "Perrita", "0999999999", "-78.485", "-0.181", "Mestizo", "Negro",
                        "Mediano", "pequeña", "llamar al dueño", SENSITIVE);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM report_fact WHERE report_type IS NULL AND status IS NULL",
                Integer.class)).as("no placeholder rows").isZero();
        String responses = indicator("dashboard").toString() + indicator("distribution", "dimension", "AGE");
        assertThat(responses).doesNotContain(Events.PUBLISHER, "Perrita", "-78.485", "Mestizo", "reportId", "publisherId");
    }

    @Test
    @Order(9)
    void replayingTheWholeLogIntoAnEmptyDatabaseReproducesIdenticalAggregates() {
        String replayDatabase = createDatabase("projection_replay");
        String replayGroup = "analytics-service-replay";
        // Command-line arguments: they take precedence over application.yml, like ECS environment.
        try (ConfigurableApplicationContext replay = new SpringApplicationBuilder(AnalyticsApplication.class).run(
                "--server.port=0",
                "--spring.datasource.url=" + jdbcUrl(replayDatabase),
                "--spring.datasource.username=" + POSTGRES.getUsername(),
                "--spring.datasource.password=" + POSTGRES.getPassword(),
                "--spring.kafka.bootstrap-servers=" + KAFKA.getBootstrapServers(),
                "--huellamap.analytics.events.topic=" + TOPIC,
                "--huellamap.analytics.events.group-id=" + replayGroup,
                "--huellamap.analytics.consumer.enabled=true",
                "--huellamap.analytics.consumer.concurrency=" + PARTITIONS)) {
            await().atMost(CONSUMED).pollInterval(Duration.ofMillis(250))
                    .until(() -> fullyConsumed(replayGroup, TOPIC, PARTITIONS));

            assertThat(stableDashboard(replay.getBean(QueryIndicatorsUseCase.class)))
                    .isEqualTo(stableDashboard(indicators));
            String facts = "SELECT report_id, report_type, species, sex, size_category, age_category, locality,"
                    + " locality_key, created_at, valid_until, data_level, attributes_version, status, closure_reason,"
                    + " closed_at, lifecycle_version FROM report_fact ORDER BY report_id";
            assertThat(replay.getBean(JdbcTemplate.class).queryForList(facts)).isEqualTo(jdbc.queryForList(facts));
            assertThat(replay.getBean(JdbcTemplate.class)
                    .queryForObject("SELECT bool_and(first_offset = 0) FROM source_coverage", Boolean.class)).isTrue();
        }
    }

    // ---- Helpers ---------------------------------------------------------------------------------

    private long insertEntry(long offset, String sha256) {
        return jdbc.queryForObject("""
                INSERT INTO quarantined_event (topic, partition_no, record_offset, reason_code, detail, payload_sha256)
                VALUES (?, 0, ?, 'TEST_ENTRY', 'test', ?) RETURNING id""", Long.class, TOPIC, offset, sha256);
    }

    private String retryStatus(long id) throws Exception {
        return call(as("ADMIN", post("/api/analytics/admin/quarantine/{id}/retry", id))).get("status").asText();
    }

    private double counter(String outcome) {
        var counter = meters.find("analytics.events.processed").tag("outcome", outcome).counter();
        return counter == null ? 0 : counter.count();
    }

    private static Long nullable(JsonNode node) {
        return node == null || node.isNull() || node.isMissingNode() ? null : node.asLong();
    }

    private static Map<String, Long> nullableMap(JsonNode node) {
        Map<String, Long> map = new LinkedHashMap<>();
        node.fields().forEachRemaining(entry -> map.put(entry.getKey(), nullable(entry.getValue())));
        return map;
    }

    private static List<Map.Entry<String, Long>> buckets(JsonNode response) {
        List<Map.Entry<String, Long>> list = new ArrayList<>();
        response.at("/data/buckets").forEach(bucket -> list.add(
                new AbstractMap.SimpleEntry<>(bucket.get("key").asText(), nullable(bucket.get("count")))));
        return list;
    }
}
