package org.huellamap.search.application;

import org.huellamap.search.application.SourcePosition.SourcePartition;
import org.huellamap.search.application.port.in.ManageIndexGenerationsUseCase.RebuildRequest;
import org.huellamap.search.application.port.in.ManageIndexGenerationsUseCase.RebuildResult;
import org.huellamap.search.application.port.out.GenerationRegistry;
import org.huellamap.search.application.port.out.IndexAdministration;
import org.huellamap.search.application.port.out.ReportEventLog;
import org.huellamap.search.domain.ReportEvent;
import org.huellamap.search.support.InMemoryProjection;
import org.huellamap.search.support.Reports;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class IndexGenerationServiceTest {
    private static final String TOPIC = "reports.events";
    private static final ProjectionTarget LIVE = new ProjectionTarget("huellamap-reports-v1");
    private static final ProjectionTarget NEXT = new ProjectionTarget("huellamap-reports-v2");

    private final InMemoryProjection projection = new InMemoryProjection(LIVE);
    private final FakeLog log = new FakeLog(2);
    private final FakeAdmin admin = new FakeAdmin();
    private final MutableClock clock = new MutableClock();
    private final IndexGenerationService service =
            new IndexGenerationService(projection.registry, admin, log, projection.service, clock, projection.operations, projection.synchronizer);

    private ReportEvent append(int partition, ReportEvent event) {
        log.append(partition, event);
        return event;
    }

    @Test
    void replaysUpToThePerPartitionBarrierAndPromotes() {
        UUID a = UUID.randomUUID();
        UUID b = UUID.randomUUID();
        append(0, Reports.upsert(a, 0));
        append(1, Reports.upsert(b, 0));
        append(0, Reports.upsert(a, 1));
        append(1, Reports.close(b, 1L));

        RebuildResult result = service.rebuild(new RebuildRequest(NEXT, true, Duration.ofMinutes(1)));

        assertThat(result.promoted()).isTrue();
        assertThat(result.replayedEvents()).isEqualTo(4);
        assertThat(projection.registry.barriers.get(NEXT))
                .isEqualTo(Map.of(new SourcePartition(TOPIC, 0), 2L, new SourcePartition(TOPIC, 1), 2L));
        assertThat(projection.registry.active()).contains(NEXT);
        assertThat(projection.registry.statuses.get(LIVE)).isEqualTo(GenerationRegistry.Status.RETIRED);
        assertThat(admin.readTarget).isEqualTo(NEXT);
        assertThat(projection.index.version(NEXT, a)).isEqualTo(1L);
        assertThat(projection.index.contains(NEXT, b)).isFalse();
    }

    @Test
    void eventsAfterTheBarrierBelongToTheLiveConsumerNotToTheReplay() {
        UUID before = UUID.randomUUID();
        UUID after = UUID.randomUUID();
        append(0, Reports.upsert(before, 0));
        // Between registration and the end of the replay, the live consumer handles a new event:
        // it is written to the building generation too, so the replay does not need to reach it.
        log.beforeFirstPoll = () -> {
            ReportEvent late = append(0, Reports.upsert(after, 0));
            projection.service.project(late, new SourcePosition(TOPIC, 0, 1));
        };

        RebuildResult result = service.rebuild(new RebuildRequest(NEXT, true, Duration.ofMinutes(1)));

        assertThat(result.replayedEvents()).isEqualTo(1);
        assertThat(projection.index.contains(NEXT, before)).isTrue();
        assertThat(projection.index.contains(NEXT, after)).isTrue();
        assertThat(projection.index.contains(LIVE, after)).isTrue();
    }

    @Test
    void emptyLogIsCompleteImmediatelyAndPromotionNeedsTheBarrier() {
        RebuildResult result = service.rebuild(new RebuildRequest(NEXT, false, Duration.ofMinutes(1)));

        assertThat(result.complete()).isTrue();
        assertThat(result.promoted()).isFalse();
        assertThat(projection.registry.statuses.get(NEXT)).isEqualTo(GenerationRegistry.Status.BUILDING);

        service.promote(NEXT);
        assertThat(projection.registry.active()).contains(NEXT);
    }

    @Test
    void promotionIsRefusedBeforeTheReplayReachesTheBarrier() {
        append(0, Reports.upsert(UUID.randomUUID(), 0));
        projection.registry.register(NEXT, log::endOffsets);

        assertThatThrownBy(() -> service.promote(NEXT)).hasMessageContaining("barrier");
        assertThat(projection.registry.active()).contains(LIVE);
    }

    @Test
    void aliasMovedBeforeCommitFailureIsRestoredBeforeAbandonment() {
        service.bootstrap(LIVE);
        service.rebuild(new RebuildRequest(NEXT, false, Duration.ofMinutes(1)));
        projection.registry.afterAliasSwitch = () -> { throw new IllegalStateException("commit failed"); };

        assertThatThrownBy(() -> service.promote(NEXT)).hasMessage("commit failed");
        assertThat(admin.readTarget).isEqualTo(LIVE);
        assertThat(projection.registry.active()).contains(LIVE);

        // Simulate abrupt process loss before the compensation can run.
        admin.pointReadAliasTo(NEXT);

        service.abandon(NEXT);
        assertThat(admin.readTarget).isEqualTo(LIVE);
        assertThat(projection.registry.find(NEXT).orElseThrow().status())
                .isEqualTo(GenerationRegistry.Status.ABANDONED);
    }

    @Test
    void promotionRequiresDrainedOperationsEvenAfterOffsetsPass() {
        UUID id = UUID.randomUUID();
        service.bootstrap(LIVE);
        service.rebuild(new RebuildRequest(NEXT, false, Duration.ofMinutes(1)));
        projection.operations.enqueue(new IndexOperation(NEXT, id, 1, null, UUID.randomUUID()));

        assertThatThrownBy(() -> service.promote(NEXT)).hasMessageContaining("pending or rejected");
        assertThat(admin.readTarget).isEqualTo(LIVE);

        projection.index.rejectPermanently = true;
        projection.synchronizer.flush(NEXT, id);
        assertThatThrownBy(() -> service.promote(NEXT)).hasMessageContaining("pending or rejected");

        projection.index.rejectPermanently = false;
        projection.synchronizer.repair(NEXT, id, 1);
        service.promote(NEXT);
        assertThat(admin.readTarget).isEqualTo(NEXT);
    }

    @Test
    void rerunResumesFromCommittedPositions() {
        append(0, Reports.upsert(UUID.randomUUID(), 0));
        service.rebuild(new RebuildRequest(NEXT, false, Duration.ofMinutes(1)));

        RebuildResult again = service.rebuild(new RebuildRequest(NEXT, true, Duration.ofMinutes(1)));

        assertThat(again.replayedEvents()).isZero();
        assertThat(again.promoted()).isTrue();
    }

    @Test
    void invalidMessagesAreQuarantinedWithoutTheirBody() {
        log.appendInvalid(0, new InvalidReportEventException("INVALID_JSON", "not json"));

        service.rebuild(new RebuildRequest(NEXT, false, Duration.ofMinutes(1)));

        assertThat(projection.deadLetters.letters).singleElement().satisfies(letter -> {
            assertThat(letter.reasonCode()).isEqualTo("INVALID_JSON");
            assertThat(letter.payloadSha256()).hasSize(64);
            assertThat(letter.position().offset()).isZero();
        });
    }

    @Test
    void safetyLimitStopsAReplayThatCannotProgress() {
        append(0, Reports.upsert(UUID.randomUUID(), 0));
        log.stalled = true;

        assertThatThrownBy(() -> service.rebuild(new RebuildRequest(NEXT, true, Duration.ofSeconds(5))))
                .hasMessageContaining("did not reach its barrier");
        assertThat(projection.registry.active()).contains(LIVE);
    }

    @Test
    void abandonedOrRetiredGenerationsCannotBeRebuiltOrPromoted() {
        service.rebuild(new RebuildRequest(NEXT, false, Duration.ofMinutes(1)));
        service.abandon(NEXT);

        assertThat(projection.registry.lockWriteTargets()).containsExactly(LIVE);
        assertThatThrownBy(() -> service.rebuild(new RebuildRequest(NEXT, true, Duration.ofMinutes(1))))
                .hasMessageContaining("ABANDONED");
        assertThatThrownBy(() -> service.promote(NEXT)).hasMessageContaining("ABANDONED");
    }

    @Test
    void bootstrapAdoptsTheIndexBehindAnExistingReadAlias() {
        InMemoryProjection fresh = new InMemoryProjection(LIVE);
        fresh.registry.statuses.clear();
        admin.readTarget = NEXT;
        IndexGenerationService bootstrap = new IndexGenerationService(fresh.registry, admin, log, fresh.service, clock, fresh.operations, fresh.synchronizer);

        assertThat(bootstrap.bootstrap(LIVE)).isEqualTo(NEXT);
        assertThat(fresh.registry.active()).contains(NEXT);
    }

    // ---- fakes ---------------------------------------------------------------------------

    static final class FakeAdmin implements IndexAdministration {
        ProjectionTarget readTarget;
        final List<ProjectionTarget> created = new ArrayList<>();

        @Override
        public void createGeneration(ProjectionTarget target) {
            created.add(target);
        }

        @Override
        public void pointReadAliasTo(ProjectionTarget target) {
            readTarget = target;
        }

        @Override
        public Optional<ProjectionTarget> readTarget() {
            return Optional.ofNullable(readTarget);
        }
    }

    final class MutableClock extends Clock {
        Instant now = Instant.parse("2026-12-11T00:00:00Z");

        @Override
        public ZoneOffset getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(java.time.ZoneId zone) {
            return this;
        }

        @Override
        public Instant instant() {
            now = now.plusSeconds(1);
            return now;
        }
    }

    /** A partitioned log with per-reader committed positions. */
    static final class FakeLog implements ReportEventLog {
        final Map<Integer, List<ReportEventLog.Delivery>> partitions = new HashMap<>();
        final Map<String, Map<SourcePartition, Long>> committed = new HashMap<>();
        Runnable beforeFirstPoll;
        boolean stalled;

        FakeLog(int partitionCount) {
            for (int partition = 0; partition < partitionCount; partition++) {
                partitions.put(partition, new ArrayList<>());
            }
        }

        void append(int partition, ReportEvent event) {
            List<Delivery> records = partitions.get(partition);
            records.add(new Delivery(new SourcePosition(TOPIC, partition, records.size()), event, null, 10, null));
        }

        void appendInvalid(int partition, InvalidReportEventException failure) {
            List<Delivery> records = partitions.get(partition);
            records.add(new Delivery(new SourcePosition(TOPIC, partition, records.size()), null, failure, 8,
                    "a".repeat(64)));
        }

        @Override
        public Map<SourcePartition, Long> endOffsets() {
            Map<SourcePartition, Long> ends = new HashMap<>();
            partitions.forEach((partition, records) -> ends.put(new SourcePartition(TOPIC, partition), (long) records.size()));
            return ends;
        }

        @Override
        public ReplaySession open(String readerName) {
            Map<SourcePartition, Long> positions = new HashMap<>(committed.getOrDefault(readerName, Map.of()));
            partitions.keySet().forEach(partition -> positions.putIfAbsent(new SourcePartition(TOPIC, partition), 0L));
            return new ReplaySession() {
                private boolean polled;

                @Override
                public List<Delivery> poll() {
                    if (!polled && beforeFirstPoll != null) {
                        Runnable hook = beforeFirstPoll;
                        beforeFirstPoll = null;
                        hook.run();
                    }
                    polled = true;
                    if (stalled) {
                        return List.of();
                    }
                    List<Delivery> batch = new ArrayList<>();
                    partitions.forEach((partition, records) -> {
                        SourcePartition key = new SourcePartition(TOPIC, partition);
                        long position = positions.get(key);
                        if (position < records.size()) {
                            batch.add(records.get((int) position));
                            positions.put(key, position + 1);
                        }
                    });
                    return batch;
                }

                @Override
                public void commit() {
                    committed.put(readerName, new HashMap<>(positions));
                }

                @Override
                public Map<SourcePartition, Long> positions() {
                    return Map.copyOf(positions);
                }

                @Override
                public void close() {
                }
            };
        }
    }
}
