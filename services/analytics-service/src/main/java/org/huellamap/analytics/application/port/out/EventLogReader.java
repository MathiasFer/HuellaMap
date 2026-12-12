package org.huellamap.analytics.application.port.out;

import org.huellamap.analytics.application.InvalidReportEventException;
import org.huellamap.analytics.application.RecordFingerprint;
import org.huellamap.analytics.application.SourcePosition;
import org.huellamap.analytics.domain.ReportEvent;

import java.util.UUID;

/** Reads one event back from the log by its coordinates, to repair a quarantined event. */
public interface EventLogReader {

    /**
     * @throws NotRetainedException when the log no longer holds that offset (retention expired)
     * @throws LogUnavailableException when the log cannot be read now (broker down, timeout)
     */
    RecordedEvent read(SourcePosition position);

    /**
     * Exactly one of {@code event} and {@code failure} is set.
     *
     * @param key the record key when it is a well-formed UUID (Reports uses the aggregateId)
     */
    record RecordedEvent(ReportEvent event, InvalidReportEventException failure, RecordFingerprint fingerprint,
                         UUID key, UUID eventId) {
    }

    class NotRetainedException extends RuntimeException {
        public NotRetainedException(String message) {
            super(message);
        }
    }

    class LogUnavailableException extends RuntimeException {
        public LogUnavailableException(String message) {
            super(message, null, false, false);
        }
    }
}
