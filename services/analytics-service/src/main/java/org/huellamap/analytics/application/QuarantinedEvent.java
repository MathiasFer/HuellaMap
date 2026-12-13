package org.huellamap.analytics.application;

import java.time.Instant;
import java.util.UUID;

/**
 * A rejected event, kept without its body: the coordinates locate it in Kafka, the hash and the
 * identity prove a later read returns the same record, and the reason says why it was rejected.
 *
 * @param eventId          only when the message had a well-formed UUID there; never other content
 * @param reportId         the aggregateId, only when it is a well-formed UUID
 * @param aggregateVersion the schema 2 version, for conflicts (null otherwise)
 * @param payloadSha256    null only for an empty message, which can then never be repaired
 */
public record QuarantinedEvent(
        Long id,
        SourcePosition position,
        UUID eventId,
        UUID reportId,
        Long aggregateVersion,
        String reasonCode,
        String detail,
        Integer payloadBytes,
        String payloadSha256,
        Status status,
        int attempts,
        String lastAttempt,
        String resolution,
        Instant firstSeenAt,
        Instant resolvedAt) {

    public enum Status { OPEN, REPROCESSED, DISCARDED }

    /** A new entry, before it is stored. */
    public static QuarantinedEvent open(SourcePosition position, UUID eventId, UUID reportId, Long aggregateVersion,
                                        String reasonCode, String detail, RecordFingerprint fingerprint) {
        return new QuarantinedEvent(null, position, eventId, reportId, aggregateVersion, reasonCode, detail,
                fingerprint.bytes(), fingerprint.sha256(), Status.OPEN, 0, null, null, null, null);
    }
}
