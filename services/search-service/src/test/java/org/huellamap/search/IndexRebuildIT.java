package org.huellamap.search;

import co.elastic.clients.elasticsearch.ElasticsearchClient;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.huellamap.search.adapter.out.elasticsearch.ElasticsearchIndexAdmin;
import org.huellamap.search.application.IndexGenerationService;
import org.huellamap.search.application.IndexOperation;
import org.huellamap.search.application.IndexSynchronizer;
import org.huellamap.search.application.PermanentIndexingException;
import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.port.in.ManageIndexGenerationsUseCase.RebuildRequest;
import org.huellamap.search.application.port.in.ManageIndexGenerationsUseCase.RebuildResult;
import org.huellamap.search.application.port.out.GenerationRegistry;
import org.huellamap.search.application.port.out.DeadLetterStore;
import org.huellamap.search.application.port.out.ReportIndexWriter;
import org.huellamap.search.application.port.out.PendingIndexOperations;
import org.huellamap.search.support.EventFixtures;
import org.huellamap.search.support.IntegrationTestSupport;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.awaitility.Awaitility.await;

/**
 * Rebuild without touching Reports while the live consumer keeps writing: a producer publishes
 * events before, during and after the rebuild; the new generation must end up with exactly the
 * latest version of every report, and nothing written around the promotion may be lost.
 */
@SpringBootTest(properties = "huellamap.search.consumer.enabled=true")
class IndexRebuildIT extends IntegrationTestSupport {
    private static final String ISOLATION = "it-rebuild";
    private static final String TOPIC = topic(ISOLATION);
    private static final String READ_ALIAS = "huellamap-reports-" + ISOLATION;
    private static final ProjectionTarget LIVE = new ProjectionTarget(READ_ALIAS + "-v1");
    private static final ProjectionTarget NEXT = new ProjectionTarget(READ_ALIAS + "-v2");
    private static final Duration WAIT = Duration.ofSeconds(90);

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        registerInfrastructure(registry, ISOLATION);
    }

    @Autowired
    KafkaTemplate<String, String> kafka;
    @Autowired
    IndexGenerationService generations;
    @Autowired
    GenerationRegistry registry;
    @Autowired
    ElasticsearchIndexAdmin admin;
    @Autowired
    ElasticsearchClient elasticsearch;
    @Autowired
    PendingIndexOperations pending;
    @Autowired
    DeadLetterStore deadLetters;
    @Autowired
    JdbcTemplate jdbc;
    @Autowired
    PlatformTransactionManager transactions;

    /** Latest version per report, and whether that version is a removal. */
    private final Map<UUID, Long> latest = new ConcurrentHashMap<>();
    private final Set<UUID> removed = ConcurrentHashMap.newKeySet();

    private void publish(UUID id, long version, boolean remove) throws Exception {
        ObjectNode event = remove ? EventFixtures.closed(id, version)
                : EventFixtures.snapshot(version == 0 ? "ReportCreated" : "ReportUpdated", id, version);
        kafka.send(TOPIC, id.toString(), EventFixtures.text(event)).get();
        latest.put(id, version);
        if (remove) {
            removed.add(id);
        } else {
            removed.remove(id);
        }
    }

    /** Publishes a create, two updates and, for every third report, a closure. */
    private void publishHistory(List<UUID> ids) throws Exception {
        for (UUID id : ids) {
            publish(id, 0, false);
        }
        for (int i = 0; i < ids.size(); i++) {
            publish(ids.get(i), 1, false);
            publish(ids.get(i), 2, i % 3 == 0);
        }
    }

    private static List<UUID> reports(int count) {
        List<UUID> ids = new ArrayList<>();
        for (int i = 0; i < count; i++) {
            ids.add(UUID.randomUUID());
        }
        return ids;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> document(ProjectionTarget target, UUID id) throws Exception {
        var response = elasticsearch.get(g -> g.index(target.indexName()).id(id.toString()), Map.class);
        return response.found() ? (Map<String, Object>) response.source() : null;
    }

    private boolean matchesLatest(ProjectionTarget target) throws Exception {
        for (Map.Entry<UUID, Long> entry : latest.entrySet()) {
            Map<String, Object> source = document(target, entry.getKey());
            if (removed.contains(entry.getKey())) {
                if (source != null) {
                    return false;
                }
            } else if (source == null || ((Number) source.get("aggregateVersion")).longValue() != entry.getValue()) {
                return false;
            }
        }
        return true;
    }

    @Test
    void restoresTheAliasBeforeAbandoningAfterAnActualDatabaseRollback() {
        ProjectionTarget active = registry.active().orElseThrow();
        ProjectionTarget building = new ProjectionTarget(READ_ALIAS + "-rollback");
        admin.createGeneration(building);
        registry.register(building, Map::of);
        new TransactionTemplate(transactions).executeWithoutResult(transaction -> {
            registry.promote(building, () -> admin.pointReadAliasTo(building));
            assertThat(admin.readTarget()).contains(building);
            transaction.setRollbackOnly();
        });
        assertThat(registry.active()).contains(active);
        assertThat(admin.readTarget()).contains(building);

        generations.abandon(building);
        assertThat(admin.readTarget()).contains(active);
        assertThat(registry.find(building).orElseThrow().status()).isEqualTo(GenerationRegistry.Status.ABANDONED);
    }

    @Test
    void repairResolvesTheDatabaseQuarantineOnlyAfterTheVersionIsWritten() {
        ProjectionTarget active = registry.active().orElseThrow();
        UUID id = UUID.randomUUID();
        UUID event = UUID.randomUUID();
        pending.enqueue(new IndexOperation(active, id, 7, null, event));
        AtomicBoolean reject = new AtomicBoolean(true);
        IndexSynchronizer synchronizer = new IndexSynchronizer(pending, operation -> {
            if (reject.get()) {
                throw new PermanentIndexingException("Test mapping rejection", null);
            }
            return ReportIndexWriter.Result.WRITTEN;
        }, deadLetters);

        synchronizer.flush(active, id);
        assertThat(jdbc.queryForObject("""
                SELECT rejected FROM index_operation WHERE projection = ? AND report_id = ?
                """, Boolean.class, active.indexName(), id)).isTrue();
        assertThat(jdbc.queryForObject("""
                SELECT count(*) FROM dead_letter_event WHERE event_id = ? AND resolved_at IS NULL
                """, Integer.class, event.toString())).isEqualTo(1);
        assertThatThrownBy(() -> synchronizer.repair(active, id, 6)).hasMessageContaining("no matching");

        reject.set(false);
        synchronizer.repair(active, id, 7);
        assertThat(jdbc.queryForObject("""
                SELECT count(*) FROM index_operation WHERE projection = ? AND report_id = ?
                """, Integer.class, active.indexName(), id)).isZero();
        assertThat(jdbc.queryForObject("""
                SELECT count(*) FROM dead_letter_event WHERE event_id = ? AND resolved_at IS NOT NULL
                """, Integer.class, event.toString())).isEqualTo(1);
    }

    @Test
    void lockedPendingOperationPreventsPromotionWithSatisfiedOffsetBarrier() throws Exception {
        ProjectionTarget active = registry.active().orElseThrow();
        ProjectionTarget building = new ProjectionTarget(READ_ALIAS + "-locked");
        admin.createGeneration(building);
        registry.register(building, Map::of);
        UUID id = UUID.randomUUID();
        pending.enqueue(new IndexOperation(building, id, 1, null, UUID.randomUUID()));

        CountDownLatch rowLocked = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        CompletableFuture<Void> lock = CompletableFuture.runAsync(() ->
                new TransactionTemplate(transactions).executeWithoutResult(transaction -> {
                    jdbc.queryForObject("""
                            SELECT version FROM index_operation
                             WHERE projection = ? AND report_id = ? FOR UPDATE
                            """, Long.class, building.indexName(), id);
                    rowLocked.countDown();
                    try {
                        if (!release.await(15, TimeUnit.SECONDS)) {
                            throw new IllegalStateException("Timed out waiting to release the pending row.");
                        }
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                        throw new IllegalStateException(interrupted);
                    }
                }));
        try {
            assertThat(rowLocked.await(10, TimeUnit.SECONDS)).isTrue();
            assertThat(pending.process(building, id, operation -> true)).isFalse();
            assertThatThrownBy(() -> generations.promote(building)).hasMessageContaining("pending or rejected");
            assertThat(admin.readTarget()).contains(active);
        } finally {
            release.countDown();
            lock.get(10, TimeUnit.SECONDS);
        }
        assertThat(pending.process(building, id, operation -> true)).isTrue();
        generations.abandon(building);
    }

    @Test
    void rebuildWithConcurrentLiveWritesLosesNoEventAcrossPromotion() throws Exception {
        publishHistory(reports(30));
        await().atMost(WAIT).until(() -> matchesLatest(LIVE));

        // Keep publishing while the rebuild registers, replays and promotes.
        AtomicBoolean producing = new AtomicBoolean(true);
        List<UUID> concurrent = reports(60);
        CompletableFuture<Void> producer = CompletableFuture.runAsync(() -> {
            try {
                for (int i = 0; i < concurrent.size() && producing.get(); i++) {
                    UUID id = concurrent.get(i);
                    publish(id, 0, false);
                    publish(id, 1, i % 4 == 0);
                }
            } catch (Exception failure) {
                throw new IllegalStateException(failure);
            }
        });

        RebuildResult result = generations.rebuild(new RebuildRequest(NEXT, true, Duration.ofMinutes(3)));
        producer.join();
        producing.set(false);
        // And after the promotion.
        publishHistory(reports(10));

        assertThat(result.promoted()).isTrue();
        assertThat(registry.active()).contains(NEXT);
        assertThat(registry.find(LIVE).orElseThrow().status()).isEqualTo(GenerationRegistry.Status.RETIRED);
        assertThat(registry.find(NEXT).orElseThrow().barrier()).isNotEmpty();
        assertThat(admin.indicesFor(READ_ALIAS)).isEqualTo(Set.of(NEXT.indexName()));

        await().atMost(WAIT).until(() -> pending.count() == 0 && matchesLatest(NEXT));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM processed_event WHERE projection = ?", Long.class,
                NEXT.indexName())).as("each event handled once per generation")
                .isEqualTo(jdbc.queryForObject("SELECT count(DISTINCT event_id) FROM processed_event WHERE projection = ?",
                        Long.class, NEXT.indexName()));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM dead_letter_event WHERE resolved_at IS NULL",
                Long.class)).isZero();

        // A promoted generation cannot be rebuilt again; a new rebuild uses a new generation.
        assertThatThrownBy(() -> generations.rebuild(new RebuildRequest(NEXT, true, Duration.ofMinutes(1))))
                .hasMessageContaining("ACTIVE");
    }
}
