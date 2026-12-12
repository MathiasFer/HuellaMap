package org.huellamap.search.application;

import org.huellamap.search.application.port.out.GenerationRegistry;
import org.huellamap.search.domain.ProcessingOutcome;
import org.huellamap.search.domain.ReportEvent;
import org.huellamap.search.support.InMemoryProjection;
import org.huellamap.search.support.Reports;
import org.junit.jupiter.api.Test;

import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class ReportProjectionServiceTest {
    private static final ProjectionTarget TARGET = new ProjectionTarget("huellamap-reports-v1");
    private static final ProjectionTarget NEXT = new ProjectionTarget("huellamap-reports-v2");

    private final InMemoryProjection projection = new InMemoryProjection(TARGET);
    private final ReportProjectionService service = projection.service;
    private final UUID reportId = UUID.randomUUID();
    private long offset;

    private ProcessingOutcome project(ReportEvent event) {
        return service.project(event, new SourcePosition("reports.events", 0, offset++));
    }

    @Test
    void appliesCreateThenUpdate() {
        assertThat(project(Reports.upsert(reportId, 0))).isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(project(Reports.upsert(reportId, 1))).isEqualTo(ProcessingOutcome.APPLIED);

        assertThat(projection.index.version(TARGET, reportId)).isEqualTo(1L);
        assertThat(projection.ledger.state(TARGET, reportId).lastVersion()).isEqualTo(1L);
        assertThat(projection.operations.count()).isZero();
    }

    @Test
    void duplicateEventIdIsNotAppliedTwice() {
        ReportEvent event = Reports.upsert(reportId, 0);

        project(event);
        assertThat(project(event)).isEqualTo(ProcessingOutcome.DUPLICATE);
        assertThat(projection.index.writes).isEqualTo(1);
    }

    @Test
    void identicalRedeliveryWithNewEventIdIsUnchangedAndConflictingOneIsQuarantined() {
        project(Reports.upsert(reportId, 3));

        assertThat(project(Reports.upsert(reportId, 3))).isEqualTo(ProcessingOutcome.UNCHANGED);
        assertThat(project(Reports.upsert(reportId, 3, "Contenido distinto"))).isEqualTo(ProcessingOutcome.CONFLICT);

        assertThat(projection.index.writes).isEqualTo(1);
        assertThat(projection.index.description(TARGET, reportId)).isEqualTo(Reports.document(reportId).description());
        assertThat(projection.deadLetters.letters).singleElement()
                .satisfies(letter -> {
                    assertThat(letter.reasonCode()).isEqualTo("CONFLICT");
                    assertThat(letter.position().offset()).isEqualTo(2);
                    assertThat(letter.payloadSha256()).isNull();
                });
    }

    @Test
    void outOfOrderUpdateIsStaleAndDoesNotTouchTheIndex() {
        project(Reports.upsert(reportId, 3));

        assertThat(project(Reports.upsert(reportId, 2))).isEqualTo(ProcessingOutcome.STALE);
        assertThat(projection.index.writes).isEqualTo(1);
        assertThat(projection.index.version(TARGET, reportId)).isEqualTo(3L);
    }

    @Test
    void staleRemovalNeverDeletesANewerDocument() {
        project(Reports.upsert(reportId, 3));

        assertThat(project(Reports.close(reportId, 2L))).isEqualTo(ProcessingOutcome.STALE);
        assertThat(projection.index.contains(TARGET, reportId)).isTrue();
    }

    @Test
    void removalIsVersionedAndALaterVersionPublishesAgain() {
        project(Reports.upsert(reportId, 0));
        project(Reports.close(reportId, 2L));
        assertThat(projection.index.contains(TARGET, reportId)).isFalse();

        assertThat(project(Reports.upsert(reportId, 1))).isEqualTo(ProcessingOutcome.STALE);
        assertThat(projection.index.contains(TARGET, reportId)).isFalse();
        assertThat(project(Reports.upsert(reportId, 3))).isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(projection.index.contains(TARGET, reportId)).isTrue();
    }

    @Test
    void removalArrivingBeforeCreationKeepsTheReportOutOfTheIndex() {
        project(Reports.close(reportId, 1L));

        assertThat(project(Reports.upsert(reportId, 0))).isEqualTo(ProcessingOutcome.STALE);
        assertThat(projection.index.contains(TARGET, reportId)).isFalse();
    }

    @Test
    void legacyClosureDeletesWithTheLastAppliedVersionAndHoldsLaterUnorderedUpserts() {
        project(Reports.upsert(reportId, 4));
        assertThat(project(Reports.close(reportId, null))).isEqualTo(ProcessingOutcome.APPLIED);

        assertThat(projection.index.contains(TARGET, reportId)).isFalse();
        assertThat(projection.index.version(TARGET, reportId)).isEqualTo(4L);
        assertThat(project(Reports.upsert(reportId, 5))).isEqualTo(ProcessingOutcome.UNORDERED);
        assertThat(projection.index.contains(TARGET, reportId)).isFalse();
        assertThat(projection.deadLetters.letters).extracting(letter -> letter.reasonCode()).containsExactly("UNORDERED");
    }

    @Test
    void legacyClosureOfAReportNeverIndexedQueuesNothing() {
        assertThat(project(Reports.close(reportId, null))).isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(projection.index.writes).isZero();
    }

    @Test
    void skipIsRecordedForDeduplicationWithoutWriting() {
        ReportEvent skip = Reports.skip(reportId);

        assertThat(project(skip)).isEqualTo(ProcessingOutcome.SKIPPED);
        assertThat(project(skip)).isEqualTo(ProcessingOutcome.DUPLICATE);
        assertThat(projection.index.writes).isZero();
    }

    @Test
    void indexFailureAfterCommitIsRecoveredByTheRedelivery() {
        ReportEvent event = Reports.upsert(reportId, 0);
        projection.index.failuresToInject = 1;

        assertThatThrownBy(() -> project(event)).isInstanceOf(IllegalStateException.class);
        // The decision is durable and the operation is queued; the index does not have it yet.
        assertThat(projection.ledger.processed(TARGET, event.eventId())).isTrue();
        assertThat(projection.operations.count()).isEqualTo(1);
        assertThat(projection.index.contains(TARGET, reportId)).isFalse();

        assertThat(project(event)).isEqualTo(ProcessingOutcome.DUPLICATE);
        assertThat(projection.index.version(TARGET, reportId)).isZero();
        assertThat(projection.operations.count()).isZero();
    }

    @Test
    void crashBetweenCommitAndIndexWriteIsRecoveredByTheSweep() {
        projection.index.failuresToInject = 1;
        assertThatThrownBy(() -> project(Reports.upsert(reportId, 2))).isInstanceOf(IllegalStateException.class);

        assertThat(projection.synchronizer.flushPending(10)).isEqualTo(1);
        assertThat(projection.index.version(TARGET, reportId)).isEqualTo(2L);
    }

    @Test
    void newerDecisionReplacesAnOlderPendingOperation() {
        projection.index.failuresToInject = 1;
        assertThatThrownBy(() -> project(Reports.upsert(reportId, 1))).isInstanceOf(IllegalStateException.class);
        project(Reports.close(reportId, 2L));

        assertThat(projection.operations.count()).isZero();
        assertThat(projection.index.contains(TARGET, reportId)).isFalse();
        assertThat(projection.index.version(TARGET, reportId)).isEqualTo(2L);
    }

    @Test
    void ledgerFailureRollsBackDecisionAndOperationTogether() {
        ReportEvent event = Reports.upsert(reportId, 0);
        projection.ledger.failOnRecord = new IllegalStateException("database down");

        assertThatThrownBy(() -> project(event)).hasMessage("database down");
        assertThat(projection.ledger.processed(TARGET, event.eventId())).isFalse();
        assertThat(projection.operations.count()).isZero();
        assertThat(projection.index.writes).isZero();

        assertThat(project(event)).isEqualTo(ProcessingOutcome.APPLIED);
    }

    @Test
    void permanentRejectionIsRetainedAndCanBeRepairedWithoutANewEvent() {
        projection.index.rejectPermanently = true;
        assertThat(project(Reports.upsert(reportId, 0))).isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(projection.operations.count()).isEqualTo(1);
        assertThat(projection.synchronizer.flushPending(10)).isZero();
        assertThat(projection.deadLetters.letters).extracting(letter -> letter.reasonCode()).containsExactly("INDEX_REJECTED");

        projection.index.rejectPermanently = false;
        assertThatThrownBy(() -> projection.synchronizer.repair(TARGET, reportId, 1))
                .hasMessageContaining("no matching rejected version");
        projection.synchronizer.repair(TARGET, reportId, 0);
        assertThat(projection.operations.count()).isZero();
        assertThat(projection.index.contains(TARGET, reportId)).isTrue();
    }

    @Test
    void replayOfAnOlderRejectedVersionCannotOverwriteANewerDecision() {
        ReportEvent old = Reports.upsert(reportId, 0);
        projection.index.rejectPermanently = true;
        project(old);
        projection.index.rejectPermanently = false;
        project(Reports.upsert(reportId, 1));

        service.replay(old, TARGET, new SourcePosition("reports.events", 0, 0));
        assertThat(projection.index.version(TARGET, reportId)).isEqualTo(1L);
        assertThat(projection.operations.count()).isZero();
    }

    @Test
    void liveEventsAreWrittenToEveryGenerationBeingBuilt() {
        projection.registry.statuses.put(NEXT, GenerationRegistry.Status.BUILDING);
        ReportEvent event = Reports.upsert(reportId, 0);

        assertThat(project(event)).isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(projection.index.contains(TARGET, reportId)).isTrue();
        assertThat(projection.index.contains(NEXT, reportId)).isTrue();
        // The replay of the same event into the new generation is then a duplicate.
        assertThat(service.replay(event, NEXT, new SourcePosition("reports.events", 0, 0)))
                .isEqualTo(ProcessingOutcome.DUPLICATE);
    }

    @Test
    void stateIsScopedPerIndexGeneration() {
        ReportEvent event = Reports.upsert(reportId, 0);
        project(event);

        assertThat(service.replay(event, NEXT, new SourcePosition("reports.events", 0, 0)))
                .isEqualTo(ProcessingOutcome.APPLIED);
    }
}
