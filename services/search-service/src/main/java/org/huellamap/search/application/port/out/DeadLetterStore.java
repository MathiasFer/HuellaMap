package org.huellamap.search.application.port.out;

import org.huellamap.search.application.SourcePosition;
import org.huellamap.search.application.IndexOperation;

import java.util.UUID;

/**
 * Persistent quarantine for events that cannot be projected. It never stores the message body:
 * the coordinates identify the record in the Reports event log, and the hash proves which bytes
 * were rejected. Recovery is a replay from those coordinates (or a Reports republication) once
 * the cause is fixed.
 */
public interface DeadLetterStore {

    void store(DeadLetter letter);

    default void storeIndexFailure(IndexOperation operation) {
        store(new DeadLetter(null, operation.eventId().toString(), operation.reportId(),
                "INDEX_REJECTED", operation.target().indexName(), null, null));
    }

    default void resolveIndexFailure(IndexOperation operation) {
    }

    /**
     * @param position      log coordinates, or {@code null} when the failure was not tied to one
     *                      record (an index rejection found while synchronizing)
     * @param payloadSha256 SHA-256 of the raw message, or {@code null} if it had no body
     */
    record DeadLetter(SourcePosition position, String eventId, UUID reportId, String reasonCode, String detail,
                      Integer payloadBytes, String payloadSha256) {
    }
}
