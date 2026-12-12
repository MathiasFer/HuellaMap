package org.huellamap.analytics.application.port.in;

import org.huellamap.analytics.application.QuarantinedEvent;
import org.huellamap.analytics.domain.ProcessingOutcome;

import java.util.List;

/** Administrator operations on quarantined events. */
public interface RepairQuarantineUseCase {

    List<QuarantinedEvent> list(QuarantinedEvent.Status status, int limit);

    /**
     * Reads the event again from Kafka by its coordinates and, if it is now processable, projects
     * it. Nothing is reprocessed from stored content: the quarantine keeps no message bodies.
     */
    RepairResult retry(long id);

    /** Closes an entry without processing it (for example, a confirmed conflict). */
    QuarantinedEvent discard(long id, String note);

    enum RepairStatus {
        /** The event was projected; {@code outcome} says how. The entry is closed. */
        REPROCESSED,
        /** Still invalid with the current code or still conflicting. The entry stays open. */
        STILL_REJECTED,
        /** Kafka no longer retains the offset. Only discarding is possible. */
        NOT_RETAINED,
        /**
         * The record at those coordinates is not the one quarantined (different bytes, for example
         * after the topic was recreated and the offset reused). Nothing is processed.
         */
        HASH_MISMATCH,
        /** Same bytes but the event id, aggregate id or version differ from the entry. Nothing is processed. */
        IDENTITY_MISMATCH,
        /** The entry has no fingerprint (empty message): it cannot be verified, only discarded. */
        UNVERIFIABLE
    }

    record RepairResult(RepairStatus status, ProcessingOutcome outcome, String reasonCode) {
    }

    class QuarantineEntryNotFoundException extends RuntimeException {
        public QuarantineEntryNotFoundException(long id) {
            super("Quarantine entry " + id + " does not exist.");
        }
    }

    class QuarantineEntryClosedException extends RuntimeException {
        public QuarantineEntryClosedException(long id, QuarantinedEvent.Status status) {
            super("Quarantine entry " + id + " is already " + status + ".");
        }
    }
}
