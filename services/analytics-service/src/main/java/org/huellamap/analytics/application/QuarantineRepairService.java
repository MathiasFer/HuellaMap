package org.huellamap.analytics.application;

import org.huellamap.analytics.application.port.in.RepairQuarantineUseCase;
import org.huellamap.analytics.application.port.out.EventLogReader;
import org.huellamap.analytics.application.port.out.QuarantineStore;
import org.huellamap.analytics.application.port.out.UnitOfWork;
import org.huellamap.analytics.domain.ProcessingOutcome;

import java.util.List;
import java.util.UUID;

/**
 * Repairs quarantined events safely:
 * <ul>
 *   <li>the event is read again from Kafka by its coordinates, never rebuilt from stored data;</li>
 *   <li>its SHA-256 must match the quarantined one, so a wrong or reused offset cannot be
 *       processed, and an entry without a hash is never processed;</li>
 *   <li>its event id, aggregate id and version must match the ones recorded in the entry;</li>
 *   <li>it goes through the same ordering rules as live events, so a repair can never move a
 *       report back to an older state, and repeating a repair is harmless;</li>
 *   <li>the projection change and the entry's resolution commit together.</li>
 * </ul>
 */
public class QuarantineRepairService implements RepairQuarantineUseCase {
    private final QuarantineStore quarantine;
    private final EventLogReader eventLog;
    private final ReportProjectionService projection;
    private final UnitOfWork unitOfWork;

    public QuarantineRepairService(QuarantineStore quarantine, EventLogReader eventLog,
                                   ReportProjectionService projection, UnitOfWork unitOfWork) {
        this.quarantine = quarantine;
        this.eventLog = eventLog;
        this.projection = projection;
        this.unitOfWork = unitOfWork;
    }

    @Override
    public List<QuarantinedEvent> list(QuarantinedEvent.Status status, int limit) {
        return quarantine.list(status, Math.max(1, Math.min(limit, 200)));
    }

    @Override
    public RepairResult retry(long id) {
        QuarantinedEvent entry = openEntry(id);
        if (entry.payloadSha256() == null) {
            quarantine.recordAttempt(id, RepairStatus.UNVERIFIABLE.name());
            return new RepairResult(RepairStatus.UNVERIFIABLE, null, null);
        }
        EventLogReader.RecordedEvent recorded;
        try {
            recorded = eventLog.read(entry.position());
        } catch (EventLogReader.NotRetainedException expired) {
            quarantine.recordAttempt(id, RepairStatus.NOT_RETAINED.name());
            return new RepairResult(RepairStatus.NOT_RETAINED, null, null);
        }
        if (!entry.payloadSha256().equals(recorded.fingerprint().sha256())) {
            quarantine.recordAttempt(id, RepairStatus.HASH_MISMATCH.name());
            return new RepairResult(RepairStatus.HASH_MISMATCH, null, null);
        }
        if (!sameIdentity(entry, recorded)) {
            quarantine.recordAttempt(id, RepairStatus.IDENTITY_MISMATCH.name());
            return new RepairResult(RepairStatus.IDENTITY_MISMATCH, null, null);
        }
        if (recorded.failure() != null) {
            quarantine.recordAttempt(id, recorded.failure().reasonCode());
            return new RepairResult(RepairStatus.STILL_REJECTED, null, recorded.failure().reasonCode());
        }
        return unitOfWork.execute(() -> {
            ProcessingOutcome outcome = projection.decide(recorded.event(), entry.position(), recorded.fingerprint(), true);
            if (outcome == ProcessingOutcome.CONFLICT) {
                quarantine.recordAttempt(id, "CONFLICT");
                return new RepairResult(RepairStatus.STILL_REJECTED, outcome, "CONFLICT");
            }
            quarantine.resolve(id, QuarantinedEvent.Status.REPROCESSED, "Reprocessed: " + outcome);
            return new RepairResult(RepairStatus.REPROCESSED, outcome, null);
        });
    }

    /**
     * Every identity field the entry recorded must match what is read back. The hash already
     * proves the bytes are equal; this also rejects an entry whose identity was recorded from a
     * different record than the one now at its coordinates.
     */
    private static boolean sameIdentity(QuarantinedEvent entry, EventLogReader.RecordedEvent recorded) {
        UUID eventId = recorded.event() != null ? recorded.event().eventId() : recorded.eventId();
        UUID reportId = recorded.event() != null ? recorded.event().reportId() : recorded.key();
        Long version = recorded.event() != null ? recorded.event().aggregateVersion() : null;
        return matches(entry.eventId(), eventId) && matches(entry.reportId(), reportId)
                && matches(entry.aggregateVersion(), version);
    }

    private static boolean matches(Object recordedInEntry, Object readBack) {
        return recordedInEntry == null || recordedInEntry.equals(readBack);
    }

    @Override
    public QuarantinedEvent discard(long id, String note) {
        openEntry(id);
        String resolution = note == null || note.isBlank() ? "Discarded by an administrator." : note.strip();
        quarantine.resolve(id, QuarantinedEvent.Status.DISCARDED, resolution);
        return quarantine.find(id).orElseThrow(() -> new QuarantineEntryNotFoundException(id));
    }

    private QuarantinedEvent openEntry(long id) {
        QuarantinedEvent entry = quarantine.find(id).orElseThrow(() -> new QuarantineEntryNotFoundException(id));
        if (entry.status() != QuarantinedEvent.Status.OPEN) {
            throw new QuarantineEntryClosedException(id, entry.status());
        }
        return entry;
    }
}
