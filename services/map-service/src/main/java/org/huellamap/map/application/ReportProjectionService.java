package org.huellamap.map.application;

import org.huellamap.map.domain.MapReport;
import org.huellamap.map.domain.ProcessingOutcome;
import org.huellamap.map.domain.ProjectionPolicy;
import org.huellamap.map.domain.ProjectionState;
import org.huellamap.map.domain.ReportEvent;
import org.springframework.transaction.support.TransactionOperations;

import java.time.Clock;
import java.util.UUID;

/**
 * Applies report events to the projection, one transaction per event. Cached answers are dropped
 * only after the commit; doing it earlier would let a query cache the previous state again.
 */
public class ReportProjectionService implements ProjectReportEventUseCase {
    private final ReportStore reports;
    private final QuarantineStore quarantine;
    private final TransactionOperations transactions;
    private final Runnable onChange;
    private final Clock clock;

    public ReportProjectionService(ReportStore reports, QuarantineStore quarantine, TransactionOperations transactions,
                                   Runnable onChange, Clock clock) {
        this.reports = reports;
        this.quarantine = quarantine;
        this.transactions = transactions;
        this.onChange = onChange;
        this.clock = clock;
    }

    @Override
    public ProcessingOutcome project(ReportEvent event, SourcePosition position, RecordFingerprint fingerprint) {
        ProcessingOutcome outcome = transactions.execute(status -> {
            if (event.change() instanceof ReportEvent.Ignore) {
                return ProcessingOutcome.SKIPPED;
            }
            ProjectionState state = reports.lock(event.reportId());
            ProcessingOutcome decision = ProjectionPolicy.decide(state, event);
            if (decision == ProcessingOutcome.APPLIED) {
                MapReport report = event.change() instanceof ReportEvent.Publish publish ? publish.report() : null;
                reports.save(event.reportId(), ProjectionPolicy.next(state, event), report);
            }
            return decision;
        });
        if (outcome == ProcessingOutcome.APPLIED) {
            onChange.run();
        }
        return outcome;
    }

    @Override
    public void quarantine(SourcePosition position, UUID eventId, UUID reportId, String reasonCode, String detail,
                           RecordFingerprint fingerprint) {
        quarantine.store(position, eventId, reportId, reasonCode, detail, fingerprint);
    }

    /** Reports emits no event when a report expires, so its location is erased here. */
    public int removeExpired() {
        int removed = reports.removeExpired(clock.instant());
        if (removed > 0) {
            onChange.run();
        }
        return removed;
    }
}
