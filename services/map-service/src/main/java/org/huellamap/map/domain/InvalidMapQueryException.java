package org.huellamap.map.domain;

public class InvalidMapQueryException extends RuntimeException {
    public enum Reason { BOUNDS, ZOOM, AREA_TOO_LARGE, DATE_ORDER, SOURCE_UNAVAILABLE }

    private final Reason reason;

    public InvalidMapQueryException(Reason reason) {
        super(reason.name(), null, false, false);
        this.reason = reason;
    }

    public Reason reason() {
        return reason;
    }
}
