package org.huellamap.map.domain;

import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

class ProjectionPolicyTest {
    private static final ReportEvent.Publish PUBLISH = new ReportEvent.Publish(new MapReport(ReportType.LOST,
            Species.DOG, "Quito", Instant.EPOCH, Instant.MAX, new GeoPoint(-0.18, -78.48)));

    private static ReportEvent event(String type, Long version, ReportEvent.Change change) {
        return new ReportEvent(UUID.randomUUID(), UUID.randomUUID(), type, version, change);
    }

    @Test
    void onlyAHigherVersionChangesTheProjection() {
        ProjectionState state = new ProjectionState(4L, false, false);
        assertThat(ProjectionPolicy.decide(ProjectionState.UNKNOWN, event("ReportCreated", 0L, PUBLISH)))
                .isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(ProjectionPolicy.decide(state, event("ReportUpdated", 5L, PUBLISH))).isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(ProjectionPolicy.decide(state, event("ReportSnapshot", 4L, PUBLISH)))
                .isEqualTo(ProcessingOutcome.DUPLICATE);
        assertThat(ProjectionPolicy.decide(state, event("ReportUpdated", 3L, PUBLISH))).isEqualTo(ProcessingOutcome.STALE);
        assertThat(ProjectionPolicy.decide(state, event("ReportClosed", 3L, new ReportEvent.Remove())))
                .isEqualTo(ProcessingOutcome.STALE);
    }

    @Test
    void anOlderUpdateNeverBringsBackAClosedReport() {
        ProjectionState closed = ProjectionPolicy.next(ProjectionState.UNKNOWN,
                event("ReportClosed", 6L, new ReportEvent.Remove()));
        assertThat(closed).isEqualTo(new ProjectionState(6L, true, false));
        assertThat(ProjectionPolicy.decide(closed, event("ReportCreated", 0L, PUBLISH))).isEqualTo(ProcessingOutcome.STALE);
    }

    @Test
    void afterAnUnversionedClosureOnlyASnapshotIsTrusted() {
        ReportEvent legacy = event("ReportClosed", null, new ReportEvent.Remove());
        ProjectionState state = ProjectionPolicy.next(new ProjectionState(2L, false, false), legacy);

        assertThat(state).isEqualTo(new ProjectionState(2L, true, true));
        assertThat(ProjectionPolicy.decide(state, legacy)).isEqualTo(ProcessingOutcome.DUPLICATE);
        assertThat(ProjectionPolicy.decide(state, event("ReportUpdated", 3L, PUBLISH))).isEqualTo(ProcessingOutcome.UNORDERED);
        assertThat(ProjectionPolicy.decide(state, event("ReportSnapshot", 3L, PUBLISH))).isEqualTo(ProcessingOutcome.APPLIED);
    }
}
