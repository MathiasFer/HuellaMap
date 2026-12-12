package org.huellamap.analytics.application;

import org.huellamap.analytics.application.port.in.ProjectReportEventUseCase;
import org.huellamap.analytics.application.port.out.ProcessedEvents;
import org.huellamap.analytics.application.port.out.QuarantineStore;
import org.huellamap.analytics.application.port.out.ReportFactsStore;
import org.huellamap.analytics.application.port.out.SourceCoverage;
import org.huellamap.analytics.application.port.out.UnitOfWork;
import org.huellamap.analytics.domain.ProcessingOutcome;
import org.huellamap.analytics.domain.ProjectionPolicy;
import org.huellamap.analytics.domain.ReportEvent;
import org.huellamap.analytics.domain.ReportFacts;

import java.util.Optional;
import java.util.UUID;

/**
 * Applies Reports events to the per-report projection. Inbox entry, facts and (for conflicts)
 * quarantine entry are written in one transaction, so a crash before the Kafka offset commit
 * leaves either nothing or the complete result; the redelivered event is then a DUPLICATE.
 */
public class ReportProjectionService implements ProjectReportEventUseCase {
    private final ReportFactsStore facts;
    private final ProcessedEvents processed;
    private final QuarantineStore quarantine;
    private final SourceCoverage coverage;
    private final UnitOfWork unitOfWork;

    public ReportProjectionService(ReportFactsStore facts, ProcessedEvents processed, QuarantineStore quarantine,
                                   SourceCoverage coverage, UnitOfWork unitOfWork) {
        this.facts = facts;
        this.processed = processed;
        this.quarantine = quarantine;
        this.coverage = coverage;
        this.unitOfWork = unitOfWork;
    }

    @Override
    public ProcessingOutcome project(ReportEvent event, SourcePosition position, RecordFingerprint fingerprint) {
        return unitOfWork.execute(() -> {
            coverage.advance(position);
            return decide(event, position, fingerprint, false);
        });
    }

    @Override
    public void quarantine(SourcePosition position, UUID eventId, UUID reportId, String reasonCode, String detail,
                           RecordFingerprint fingerprint) {
        unitOfWork.execute(() -> {
            coverage.advance(position);
            quarantine.store(QuarantinedEvent.open(position, eventId, reportId, null, reasonCode, detail,
                    fingerprint));
            return null;
        });
    }

    /**
     * Must run inside a unit of work.
     *
     * @param repair true when an administrator retries a quarantined event: a previous CONFLICT
     *               outcome for it is decided again instead of being treated as a duplicate
     */
    ProcessingOutcome decide(ReportEvent event, SourcePosition position, RecordFingerprint fingerprint,
                             boolean repair) {
        if (!event.carriesFacts()) {
            return processed.record(event, position, ProcessingOutcome.SKIPPED)
                    ? ProcessingOutcome.SKIPPED : ProcessingOutcome.DUPLICATE;
        }
        // Lock the report first: concurrent deliveries of its events are serialized, and the
        // second one sees the first one's inbox entry.
        ReportFacts current = facts.lock(event.reportId());
        Optional<ProcessingOutcome> previous = processed.find(event.eventId());
        if (previous.isPresent()) {
            if (!repair || previous.get() != ProcessingOutcome.CONFLICT) {
                return ProcessingOutcome.DUPLICATE;
            }
            processed.forget(event.eventId());
        }
        ProjectionPolicy.Decision decision = ProjectionPolicy.decide(current, event);
        if (decision.outcome() == ProcessingOutcome.APPLIED) {
            facts.save(decision.next());
        }
        processed.record(event, position, decision.outcome());
        if (decision.outcome() == ProcessingOutcome.CONFLICT && !repair) {
            quarantine.store(QuarantinedEvent.open(position, event.eventId(), event.reportId(),
                    event.aggregateVersion(), "CONFLICT", decision.detail(), fingerprint));
        }
        return decision.outcome();
    }
}
