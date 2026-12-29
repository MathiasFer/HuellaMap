package org.huellamap.map.application;

import java.time.Duration;
import java.util.UUID;

/** Output port: rejected Kafka records, identified but never stored. */
public interface QuarantineStore {
    void store(SourcePosition position, UUID eventId, UUID reportId, String reasonCode, String detail,
               RecordFingerprint fingerprint);

    long count();

    int removeOlderThan(Duration age);
}
