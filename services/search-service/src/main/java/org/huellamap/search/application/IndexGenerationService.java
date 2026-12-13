package org.huellamap.search.application;

import org.huellamap.search.application.port.in.ManageIndexGenerationsUseCase;
import org.huellamap.search.application.port.in.ProjectReportEventUseCase;
import org.huellamap.search.application.port.out.GenerationRegistry;
import org.huellamap.search.application.port.out.GenerationRegistry.Generation;
import org.huellamap.search.application.port.out.IndexAdministration;
import org.huellamap.search.application.port.out.ReportEventLog;
import org.huellamap.search.application.port.out.PendingIndexOperations;
import org.huellamap.search.application.port.out.ReportEventLog.Delivery;
import org.huellamap.search.application.port.out.ReportEventLog.ReplaySession;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.time.Clock;
import java.time.Instant;

/**
 * Index generation lifecycle: bootstrap, rebuild by replay, promotion and abandonment.
 *
 * <p>A rebuild registers the new generation first. From that moment the live consumer writes
 * every event to it as well (see {@link GenerationRegistry}), and the registry stores, per
 * partition, the offset from which it does so. The replay then reads the log from the beginning
 * with its own reader and is complete when its position reaches that barrier on every partition.
 * Completion is a fact about offsets, not a waiting period. Promotion moves the read alias
 * under the registry's exclusive lock; afterwards the live consumer writes only to the new
 * generation, which already had every event.
 */
public class IndexGenerationService implements ManageIndexGenerationsUseCase {
    private static final Logger LOGGER = LoggerFactory.getLogger(IndexGenerationService.class);

    private final GenerationRegistry registry;
    private final IndexAdministration index;
    private final ReportEventLog eventLog;
    private final ProjectReportEventUseCase projector;
    private final Clock clock;
    private final PendingIndexOperations operations;
    private final IndexSynchronizer synchronizer;

    public IndexGenerationService(GenerationRegistry registry, IndexAdministration index, ReportEventLog eventLog,
                                  ProjectReportEventUseCase projector, Clock clock, PendingIndexOperations operations, IndexSynchronizer synchronizer) {
        this.registry = registry;
        this.index = index;
        this.eventLog = eventLog;
        this.projector = projector;
        this.clock = clock;
        this.operations = operations;
        this.synchronizer = synchronizer;
    }

    @Override
    public ProjectionTarget bootstrap(ProjectionTarget initial) {
        ProjectionTarget active = registry.active()
                .or(index::readTarget) // adopt an index created before the registry existed
                .orElse(initial);
        index.createGeneration(active);
        registry.bootstrap(active);
        return registry.reconcileReads(index::pointReadAliasTo);
    }

    @Override
    public RebuildResult rebuild(RebuildRequest request) {
        ProjectionTarget target = request.target();
        Generation existing = registry.find(target).orElse(null);
        if (existing != null && existing.status() != GenerationRegistry.Status.BUILDING) {
            throw new IllegalStateException("Generation " + target.indexName() + " is " + existing.status() + ".");
        }
        index.createGeneration(target);
        Generation generation = registry.register(target, eventLog::endOffsets);
        LOGGER.info("Rebuilding {} up to barrier {}.", target.indexName(), generation.barrier());
        Instant deadline = clock.instant().plus(request.maxDuration());
        long replayed = 0;
        try (ReplaySession session = eventLog.open(readerName(target))) {
            while (!generation.barrierReachedBy(session.positions())) {
                for (Delivery delivery : session.poll()) {
                    handle(delivery, target);
                    replayed++;
                }
                session.commit();
                if (clock.instant().isAfter(deadline)) {
                    throw new IllegalStateException("Rebuild of " + target.indexName() + " did not reach its barrier within "
                            + request.maxDuration() + "; rerun to resume from the committed position.");
                }
            }
        }
        LOGGER.info("Rebuild of {} reached its barrier after {} events.", target.indexName(), replayed);
        if (!request.promote()) {
            return new RebuildResult(target, replayed, true, false);
        }
        promoteAfterDrain(target);
        return new RebuildResult(target, replayed, true, true);
    }

    @Override
    public void promote(ProjectionTarget target) {
        promote(target, false);
    }

    private void promoteAfterDrain(ProjectionTarget target) {
        long deadline = System.nanoTime() + java.time.Duration.ofSeconds(10).toNanos();
        while (true) {
            try {
                promote(target, true);
                return;
            } catch (PromotionPendingException pending) {
                if (System.nanoTime() >= deadline) {
                    throw pending;
                }
                try {
                    Thread.sleep(100);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    throw new IllegalStateException("Interrupted while waiting to promote the generation.", interrupted);
                }
            }
        }
    }

    private void promote(ProjectionTarget target, boolean drain) {
        Generation generation = registry.find(target)
                .orElseThrow(() -> new IllegalStateException("Generation " + target.indexName() + " is not registered."));
        if (generation.status() == GenerationRegistry.Status.ACTIVE) {
            registry.reconcileReads(index::pointReadAliasTo);
            return;
        }
        if (generation.status() != GenerationRegistry.Status.BUILDING) {
            throw new IllegalStateException("Generation " + target.indexName() + " is " + generation.status() + ".");
        }
        try (ReplaySession session = eventLog.open(readerName(target))) {
            if (!generation.barrierReachedBy(session.positions())) {
                throw new IllegalStateException("Generation " + target.indexName() + " has not replayed up to its barrier.");
            }
        }
        try {
            registry.promote(target, () -> {
                if (drain) {
                    synchronizer.flushGeneration(target, 32);
                }
                if (operations.hasUnfinished(target)) {
                    throw new PromotionPendingException();
                }
                index.pointReadAliasTo(target);
            });
        } catch (PromotionPendingException pending) {
            throw pending;
        } catch (RuntimeException failure) {
            try {
                // If the SQL commit was ambiguous, the active generation is authoritative.
                registry.reconcileReads(index::pointReadAliasTo);
            } catch (RuntimeException reconciliationFailure) {
                failure.addSuppressed(reconciliationFailure);
            }
            throw failure;
        }
        LOGGER.info("Promoted search index generation {}.", target.indexName());
    }

    @Override
    public void abandon(ProjectionTarget target) {
        registry.abandon(target, index::pointReadAliasTo);
        LOGGER.info("Abandoned search index generation {}; the live consumer stops writing to it.", target.indexName());
    }

    private static final class PromotionPendingException extends IllegalStateException {
        private PromotionPendingException() {
            super("Generation has pending or rejected index operations.");
        }
    }

    static String readerName(ProjectionTarget target) {
        return "search-service-rebuild-" + target.indexName();
    }

    private void handle(Delivery delivery, ProjectionTarget target) {
        if (delivery.failure() != null) {
            projector.quarantine(delivery.position(), null, delivery.failure().reasonCode(),
                    delivery.failure().getMessage(), delivery.payloadBytes(), delivery.payloadSha256());
            return;
        }
        projector.replay(delivery.event(), target, delivery.position());
    }
}
