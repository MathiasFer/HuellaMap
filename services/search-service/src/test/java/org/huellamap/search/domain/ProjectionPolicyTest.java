package org.huellamap.search.domain;

import org.huellamap.search.support.Reports;
import org.junit.jupiter.api.Test;

import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class ProjectionPolicyTest {
    private final UUID reportId = UUID.randomUUID();

    private ProjectionState applied(ProjectionState state, ReportEvent event) {
        assertThat(ProjectionPolicy.decide(state, event)).isEqualTo(ProcessingOutcome.APPLIED);
        return ProjectionPolicy.next(state, event);
    }

    @Test
    void appliesFirstEventForUnknownReport() {
        ReportEvent event = Reports.upsert(reportId, 0);
        ProjectionState state = applied(ProjectionState.unknown(reportId), event);

        assertThat(state.lastVersion()).isZero();
        assertThat(state.removed()).isFalse();
        assertThat(state.fingerprint()).isEqualTo(event.change().fingerprint());
    }

    @Test
    void rejectsOlderVersionAsStale() {
        ProjectionState state = applied(ProjectionState.unknown(reportId), Reports.upsert(reportId, 5));

        assertThat(ProjectionPolicy.decide(state, Reports.upsert(reportId, 4))).isEqualTo(ProcessingOutcome.STALE);
        assertThat(ProjectionPolicy.decide(state, Reports.close(reportId, 4L))).isEqualTo(ProcessingOutcome.STALE);
    }

    // Replaces "reappliesEqualVersion": the same version is only a duplicate when the content matches.
    @Test
    void sameVersionIsUnchangedWhenIdenticalAndConflictWhenDifferent() {
        ProjectionState state = applied(ProjectionState.unknown(reportId), Reports.upsert(reportId, 5));

        assertThat(ProjectionPolicy.decide(state, Reports.upsert(reportId, 5))).isEqualTo(ProcessingOutcome.UNCHANGED);
        assertThat(ProjectionPolicy.decide(state, Reports.upsert(reportId, 5, "Otro texto")))
                .isEqualTo(ProcessingOutcome.CONFLICT);
        assertThat(ProjectionPolicy.decide(state, Reports.close(reportId, 5L))).isEqualTo(ProcessingOutcome.CONFLICT);
    }

    // Replaces "closureIsTerminal": Reports rules order removals by version; nothing assumes they are final.
    @Test
    void removalIsOrderedByVersionAndALaterVersionPublishesAgain() {
        ProjectionState open = applied(ProjectionState.unknown(reportId), Reports.upsert(reportId, 1));
        ProjectionState removed = applied(open, Reports.close(reportId, 2L));

        assertThat(removed.removed()).isTrue();
        assertThat(removed.lastVersion()).isEqualTo(2L);
        assertThat(ProjectionPolicy.decide(removed, Reports.upsert(reportId, 1))).isEqualTo(ProcessingOutcome.STALE);
        assertThat(ProjectionPolicy.decide(removed, Reports.close(reportId, 2L))).isEqualTo(ProcessingOutcome.UNCHANGED);
        ProjectionState republished = applied(removed, Reports.upsert(reportId, 3));
        assertThat(republished.removed()).isFalse();
    }

    @Test
    void legacyClosureWithoutVersionIsAppliedButCannotBeOrdered() {
        ProjectionState state = applied(ProjectionState.unknown(reportId), Reports.upsert(reportId, 7));
        ProjectionState closed = applied(state, Reports.close(reportId, null));

        assertThat(closed).isEqualTo(new ProjectionState(reportId, 7L, true, true, state.fingerprint()));
        assertThat(ProjectionPolicy.decide(closed, Reports.close(reportId, null))).isEqualTo(ProcessingOutcome.UNCHANGED);
        assertThat(ProjectionPolicy.decide(closed, Reports.upsert(reportId, 9))).isEqualTo(ProcessingOutcome.UNORDERED);
        assertThat(ProjectionPolicy.decide(closed, Reports.upsert(reportId, 6))).isEqualTo(ProcessingOutcome.UNORDERED);
    }

    @Test
    void republicationOrVersionedRemovalRestoresOrderingAfterALegacyClosure() {
        ProjectionState closed = applied(applied(ProjectionState.unknown(reportId), Reports.upsert(reportId, 7)),
                Reports.close(reportId, null));

        ProjectionState republished = applied(closed, Reports.republish(reportId, 9));
        assertThat(republished.unorderedRemoval()).isFalse();
        assertThat(republished.removed()).isFalse();

        ProjectionState removed = applied(closed, Reports.close(reportId, 8L));
        assertThat(removed.unorderedRemoval()).isFalse();
        assertThat(ProjectionPolicy.decide(removed, Reports.upsert(reportId, 9))).isEqualTo(ProcessingOutcome.APPLIED);
    }

    @Test
    void skipEventsNeverChangeState() {
        assertThat(ProjectionPolicy.decide(ProjectionState.unknown(reportId), Reports.skip(reportId)))
                .isEqualTo(ProcessingOutcome.SKIPPED);
    }

    @Test
    void refusesMismatchedReportAndUnversionedUpserts() {
        assertThatThrownBy(() -> ProjectionPolicy.decide(ProjectionState.unknown(UUID.randomUUID()), Reports.upsert(reportId, 1)))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new ReportEvent(UUID.randomUUID(), "ReportUpdated", null, Reports.CREATED,
                new ReportChange.Upsert(Reports.document(reportId))))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void fingerprintCoversIndexedContent() {
        ReportDocument document = Reports.document(reportId);

        assertThat(document.fingerprint()).isEqualTo(Reports.document(reportId).fingerprint()).hasSize(64);
        assertThat(Reports.document(reportId, "Otro", "Iñaquito").fingerprint()).isNotEqualTo(document.fingerprint());
        assertThat(Reports.document(reportId, document.description(), "Otra").fingerprint()).isNotEqualTo(document.fingerprint());
    }
}
