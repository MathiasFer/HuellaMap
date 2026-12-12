package org.huellamap.search.application;

import org.huellamap.search.application.port.in.ProjectReportEventUseCase;
import org.huellamap.search.application.port.out.DeadLetterStore;
import org.huellamap.search.application.port.out.GenerationRegistry;
import org.huellamap.search.application.port.out.PendingIndexOperations;
import org.huellamap.search.application.port.out.ProjectionLedger;
import org.huellamap.search.application.port.out.UnitOfWork;
import org.huellamap.search.domain.ProcessingOutcome;
import org.huellamap.search.domain.ProjectionPolicy;
import org.huellamap.search.domain.ProjectionState;
import org.huellamap.search.domain.ReportChange;
import org.huellamap.search.domain.ReportEvent;

import java.util.Comparator;
import java.util.List;

/**
 * Idempotent consumer for Reports events.
 *
 * <p>Step 1, one database transaction: lock the report's ledger row, check the inbox, let the
 * domain policy decide, and store the decision together with the index operation it implies.
 * Step 2, after commit: apply pending operations to Elasticsearch with their external version.
 *
 * <p>The ledger is therefore never behind the index, and the index is never missing a committed
 * decision for long: if step 2 fails, the caller must not acknowledge the event; its
 * redelivery is a DUPLICATE in step 1 and retries step 2, and the scheduled synchronizer
 * covers a crash between the two steps.
 */
public class ReportProjectionService implements ProjectReportEventUseCase {
    private final ProjectionLedger ledger;
    private final PendingIndexOperations operations;
    private final GenerationRegistry generations;
    private final IndexSynchronizer synchronizer;
    private final DeadLetterStore deadLetters;
    private final UnitOfWork unitOfWork;

    public ReportProjectionService(ProjectionLedger ledger, PendingIndexOperations operations,
                                   GenerationRegistry generations, IndexSynchronizer synchronizer,
                                   DeadLetterStore deadLetters, UnitOfWork unitOfWork) {
        this.ledger = ledger;
        this.operations = operations;
        this.generations = generations;
        this.synchronizer = synchronizer;
        this.deadLetters = deadLetters;
        this.unitOfWork = unitOfWork;
    }

    @Override
    public ProcessingOutcome project(ReportEvent event, SourcePosition position) {
        record Decision(List<ProjectionTarget> targets, ProcessingOutcome activeOutcome) {
        }
        Decision decision = unitOfWork.execute(() -> {
            // Sorted so that concurrent writers always lock ledger rows in the same order.
            List<ProjectionTarget> targets = generations.lockWriteTargets().stream()
                    .sorted(Comparator.comparing(ProjectionTarget::indexName)).toList();
            if (targets.isEmpty()) {
                throw new IllegalStateException("No active search index generation is registered.");
            }
            ProjectionTarget active = generations.active().orElse(targets.get(0));
            ProcessingOutcome activeOutcome = null;
            for (ProjectionTarget target : targets) {
                ProcessingOutcome outcome = decide(event, target, position);
                if (target.equals(active)) {
                    activeOutcome = outcome;
                }
            }
            return new Decision(targets, activeOutcome == null ? ProcessingOutcome.SKIPPED : activeOutcome);
        });
        decision.targets().forEach(target -> synchronizer.flush(target, event.reportId()));
        return decision.activeOutcome();
    }

    @Override
    public ProcessingOutcome replay(ReportEvent event, ProjectionTarget target, SourcePosition position) {
        ProcessingOutcome outcome = unitOfWork.execute(() -> {
            generations.lockWriteTargets();
            ProcessingOutcome result = decide(event, target, position);
            if (result == ProcessingOutcome.DUPLICATE || result == ProcessingOutcome.UNCHANGED) {
                rearmRejected(target, event);
            }
            return result;
        });
        synchronizer.flush(target, event.reportId());
        return outcome;
    }

    @Override
    public void quarantine(SourcePosition position, String eventId, String reasonCode, String detail,
                           Integer payloadBytes, String payloadSha256) {
        deadLetters.store(new DeadLetterStore.DeadLetter(position, eventId, null, reasonCode, detail,
                payloadBytes, payloadSha256));
    }

    private ProcessingOutcome decide(ReportEvent event, ProjectionTarget target, SourcePosition position) {
        // Lock first so that writers handling the same report are serialized and the second one
        // sees the first one's inbox entry.
        ProjectionState state = ledger.lock(target, event.reportId());
        if (ledger.isProcessed(target, event.eventId())) {
            return ProcessingOutcome.DUPLICATE;
        }
        ProcessingOutcome outcome = ProjectionPolicy.decide(state, event);
        ProjectionState next = state;
        if (outcome == ProcessingOutcome.APPLIED) {
            next = ProjectionPolicy.next(state, event);
            enqueue(target, event, state, next);
        }
        ledger.record(target, event, next, outcome);
        if (outcome.needsAttention()) {
            deadLetters.store(new DeadLetterStore.DeadLetter(position, event.eventId().toString(), event.reportId(),
                    outcome.name(), "Event " + event.eventType() + " v" + event.aggregateVersion()
                    + " was not applied to " + target.indexName() + ".", null, null));
        }
        return outcome;
    }

    private void rearmRejected(ProjectionTarget target, ReportEvent event) {
        ProjectionState current = ledger.lock(target, event.reportId());
        Long version = event.aggregateVersion();
        if (version == null || !version.equals(current.lastVersion()) ||
                !event.change().fingerprint().equals(current.fingerprint())) {
            return;
        }
        ReportChange change = event.change();
        if (change instanceof ReportChange.Skip) {
            return;
        }
        operations.rearm(new IndexOperation(target, event.reportId(), version,
                change instanceof ReportChange.Upsert upsert ? upsert.document() : null, event.eventId()));
    }

    private void enqueue(ProjectionTarget target, ReportEvent event, ProjectionState before, ProjectionState after) {
        if (event.change() instanceof ReportChange.Upsert upsert) {
            operations.enqueue(new IndexOperation(target, event.reportId(), after.lastVersion(),
                    upsert.document(), event.eventId()));
            return;
        }
        // A removal. Versioned removals carry their own version. A legacy one is deleted with the
        // last version the ledger applied, which is the highest the index can hold, so even this
        // delete cannot remove a newer document. With no version ever applied there is nothing
        // in the index to delete.
        Long version = event.aggregateVersion() != null ? event.aggregateVersion() : before.lastVersion();
        if (version != null) {
            operations.enqueue(new IndexOperation(target, event.reportId(), version, null, event.eventId()));
        }
    }
}
