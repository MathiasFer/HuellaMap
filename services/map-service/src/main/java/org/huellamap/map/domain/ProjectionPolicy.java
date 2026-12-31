package org.huellamap.map.domain;

/**
 * Decides whether an event may change the projection. The report version is the only order: Kafka
 * redeliveries and replays carry an equal or lower version and change nothing, so no table of
 * processed event ids is needed.
 *
 * <p>Schema 1 closures carry no version. They are applied, because a closed report must not stay
 * on the map, and from then on only a snapshot or a versioned removal is trusted (the same rule as
 * Search).
 */
public final class ProjectionPolicy {
    private ProjectionPolicy() {
    }

    public static ProcessingOutcome decide(ProjectionState state, ReportEvent event) {
        if (event.change() instanceof ReportEvent.Ignore) {
            return ProcessingOutcome.SKIPPED;
        }
        if (event.version() == null) {
            return state.removed() ? ProcessingOutcome.DUPLICATE : ProcessingOutcome.APPLIED;
        }
        if (state.unorderedRemoval() && event.change() instanceof ReportEvent.Publish && !event.isSnapshot()) {
            return ProcessingOutcome.UNORDERED;
        }
        if (state.version() == null || event.version() > state.version()) {
            return ProcessingOutcome.APPLIED;
        }
        return event.version().equals(state.version()) ? ProcessingOutcome.DUPLICATE : ProcessingOutcome.STALE;
    }

    /** The state after applying {@code event}; only meaningful when the outcome is APPLIED. */
    public static ProjectionState next(ProjectionState state, ReportEvent event) {
        boolean removed = event.change() instanceof ReportEvent.Remove;
        return event.version() == null
                ? new ProjectionState(state.version(), true, true)
                : new ProjectionState(event.version(), removed, false);
    }
}
