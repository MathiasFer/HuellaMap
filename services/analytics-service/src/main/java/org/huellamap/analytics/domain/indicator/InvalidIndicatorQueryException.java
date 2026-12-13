package org.huellamap.analytics.domain.indicator;

/** A query that cannot produce a meaningful indicator; mapped to HTTP 400 by its reason. */
public class InvalidIndicatorQueryException extends RuntimeException {
    public enum Reason {
        RANGE_ORDER, WHOLE_MONTHS, RANGE_TOO_LONG, GRANULARITY_TOO_FINE, LOCALITY_TOO_LONG, INVALID_FILTER
    }

    private final Reason reason;

    public InvalidIndicatorQueryException(Reason reason, String message) {
        super(message);
        this.reason = reason;
    }

    public Reason reason() {
        return reason;
    }
}
