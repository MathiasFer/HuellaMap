package org.huellamap.search.application;

/**
 * A message that can never be projected, whatever the number of retries. It is moved to the
 * dead-letter store and its offset is committed so the partition keeps moving.
 */
public class InvalidReportEventException extends RuntimeException {
    private final String reasonCode;

    public InvalidReportEventException(String reasonCode, String message) {
        super(message);
        this.reasonCode = reasonCode;
    }

    public InvalidReportEventException(String reasonCode, String message, Throwable cause) {
        super(message, cause);
        this.reasonCode = reasonCode;
    }

    public String reasonCode() {
        return reasonCode;
    }
}
