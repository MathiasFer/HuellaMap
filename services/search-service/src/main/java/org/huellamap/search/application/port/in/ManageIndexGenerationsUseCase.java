package org.huellamap.search.application.port.in;

import org.huellamap.search.application.ProjectionTarget;

import java.time.Duration;

/** Operations on index generations: bootstrap at startup, rebuild/replay, promotion, rollback of a rebuild. */
public interface ManageIndexGenerationsUseCase {

    /** Ensures there is an active generation and that the read alias points to it. */
    ProjectionTarget bootstrap(ProjectionTarget initial);

    RebuildResult rebuild(RebuildRequest request);

    /** Promotes a generation that has replayed up to its barrier. */
    void promote(ProjectionTarget target);

    void abandon(ProjectionTarget target);

    /**
     * @param promote     move reads to the generation as soon as it reaches its barrier
     * @param maxDuration safety limit only; completion is decided by the offset barrier
     */
    record RebuildRequest(ProjectionTarget target, boolean promote, Duration maxDuration) {
    }

    record RebuildResult(ProjectionTarget target, long replayedEvents, boolean complete, boolean promoted) {
    }
}
