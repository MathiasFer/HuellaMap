package org.huellamap.analytics.application;

/**
 * A message that can never be processed as it is (malformed, missing fields, unsupported schema).
 * It is permanent: retrying cannot help, so it is quarantined. The reason code is stable and the
 * message never quotes the event's content, and no parser exception is attached as a cause: Jackson
 * and enum parsing messages echo fragments of the payload, which would then reach the logs.
 */
public class InvalidReportEventException extends RuntimeException {
    private final String reasonCode;

    public InvalidReportEventException(String reasonCode, String message) {
        // No stack trace either: it is an expected outcome, logged as one line with its code.
        super(message, null, false, false);
        this.reasonCode = reasonCode;
    }

    public String reasonCode() {
        return reasonCode;
    }
}
