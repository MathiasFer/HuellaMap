package org.huellamap.search.adapter.in.rebuild;

import org.huellamap.search.application.IndexSynchronizer;
import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.port.in.ManageIndexGenerationsUseCase;
import org.huellamap.search.application.port.in.ManageIndexGenerationsUseCase.RebuildRequest;
import org.huellamap.search.application.port.in.ManageIndexGenerationsUseCase.RebuildResult;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.time.Duration;
import java.util.UUID;

/**
 * Command-line entry point of the one-off rebuild job ({@code SPRING_PROFILES_ACTIVE=<env>,rebuild}).
 * It only translates settings into a use-case call; the orchestration lives in the application layer.
 */
public class IndexRebuildRunner {
    private static final Logger LOGGER = LoggerFactory.getLogger(IndexRebuildRunner.class);

    private final ManageIndexGenerationsUseCase generations;
    private final Settings settings;
    private final IndexSynchronizer synchronizer;

    public IndexRebuildRunner(ManageIndexGenerationsUseCase generations, Settings settings, IndexSynchronizer synchronizer) {
        this.generations = generations;
        this.settings = settings;
        this.synchronizer = synchronizer;
    }

    public void run() {
        ProjectionTarget target = new ProjectionTarget(settings.targetIndex());
        switch (settings.action()) {
            case REBUILD -> {
                RebuildResult result = generations.rebuild(
                        new RebuildRequest(target, settings.autoPromote(), settings.maxDuration()));
                LOGGER.info("Rebuild finished: index={} events={} complete={} promoted={}",
                        target.indexName(), result.replayedEvents(), result.complete(), result.promoted());
            }
            case PROMOTE -> generations.promote(target);
            case ABANDON -> generations.abandon(target);
            case REPAIR -> {
                if (settings.reportId() == null || settings.version() == null || settings.version() < 0) {
                    throw new IllegalArgumentException("Repair requires a report ID and non-negative version.");
                }
                synchronizer.repair(target, settings.reportId(), settings.version());
            }
        }
    }

    public enum Action {
        REBUILD,
        PROMOTE,
        ABANDON,
        REPAIR
    }

    public record Settings(String targetIndex, Action action, boolean autoPromote, Duration maxDuration, UUID reportId, Long version) {
    }
}
