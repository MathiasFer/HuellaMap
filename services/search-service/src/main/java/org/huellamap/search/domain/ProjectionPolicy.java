package org.huellamap.search.domain;

/**
 * Decides whether an event may change the projection, given what is already known about the
 * report. Pure domain logic: deduplication by event id happens before, in the application layer.
 *
 * <p>Ordering is by aggregate version only. Reports increments {@code reports.version} on every
 * update and closure, so a higher version is always newer; a lower one is stale; the same one
 * must carry the same content. A non-public status is an ordinary versioned removal: Reports
 * has no reopen operation today, but nothing here depends on that.
 *
 * <p>Legacy closures (schema 1) carry no version. They are applied, because leaving a closed
 * report searchable would leak it, but they cannot be ordered against versioned events. Until a
 * versioned removal or a {@code ReportSnapshot} restates the report, later versioned upserts are
 * reported as {@link ProcessingOutcome#UNORDERED} and kept out of the index.
 */
public final class ProjectionPolicy {

    private ProjectionPolicy() {
    }

    public static ProcessingOutcome decide(ProjectionState state, ReportEvent event) {
        if (!state.reportId().equals(event.reportId())) {
            throw new IllegalArgumentException("State and event refer to different reports.");
        }
        ReportChange change = event.change();
        if (change instanceof ReportChange.Skip) {
            return ProcessingOutcome.SKIPPED;
        }
        Long incoming = event.aggregateVersion();
        if (incoming == null) {
            // Only removals may be unversioned (enforced by ReportEvent).
            return state.removed() ? ProcessingOutcome.UNCHANGED : ProcessingOutcome.APPLIED;
        }
        if (state.unorderedRemoval() && change instanceof ReportChange.Upsert && !event.isRepublication()) {
            return ProcessingOutcome.UNORDERED;
        }
        Long last = state.lastVersion();
        if (last == null || incoming > last) {
            return ProcessingOutcome.APPLIED;
        }
        if (incoming < last) {
            return ProcessingOutcome.STALE;
        }
        return change.fingerprint().equals(state.fingerprint())
                ? ProcessingOutcome.UNCHANGED
                : ProcessingOutcome.CONFLICT;
    }

    /** The state after applying {@code event}; only meaningful when the outcome is APPLIED. */
    public static ProjectionState next(ProjectionState state, ReportEvent event) {
        boolean removed = event.change() instanceof ReportChange.Remove;
        if (event.aggregateVersion() == null) {
            return new ProjectionState(state.reportId(), state.lastVersion(), true, true, state.fingerprint());
        }
        return new ProjectionState(state.reportId(), event.aggregateVersion(), removed, false,
                event.change().fingerprint());
    }
}
