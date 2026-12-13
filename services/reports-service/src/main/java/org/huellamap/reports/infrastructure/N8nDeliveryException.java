package org.huellamap.reports.infrastructure;

/**
 * A webhook delivery that n8n did not durably accept. The kind decides how the adapter retries it.
 */
public class N8nDeliveryException extends RuntimeException {
    public enum Kind {
        /** n8n is unreachable, restarting or not yet serving the workflow. Does not consume attempts. */
        UNAVAILABLE,
        /** n8n answered but could not complete the action. Consumes one of the bounded attempts. */
        TRANSIENT,
        /** The event or configuration cannot succeed without operator action. Dead-lettered at once. */
        PERMANENT
    }

    private final Kind kind;
    private final Integer status;

    public N8nDeliveryException(Kind kind, Integer status, String message) {
        super(message);
        this.kind = kind;
        this.status = status;
    }

    public N8nDeliveryException(Kind kind, Integer status, String message, Throwable cause) {
        super(message, cause);
        this.kind = kind;
        this.status = status;
    }

    public Kind kind() {
        return kind;
    }

    public Integer status() {
        return status;
    }

    /** Classifies an HTTP status returned by the n8n webhook or its TLS proxy. */
    public static Kind classify(int status) {
        if (status == 404 || status == 409 || status == 502 || status == 503 || status == 504) {
            // 404: workflow not registered yet after a restart. 409: the same event is in progress.
            // 502/503/504: n8n is starting, shutting down or unreachable behind the proxy.
            // A failed workflow action answers 500 and therefore consumes an attempt.
            return Kind.UNAVAILABLE;
        }
        if (status == 408 || status == 425 || status == 429 || status >= 500) {
            return Kind.TRANSIENT;
        }
        return Kind.PERMANENT;
    }
}
