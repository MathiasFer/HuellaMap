package org.huellamap.reports.application.port;

import java.time.Duration;

public final class ImageAnalysisFailure extends RuntimeException {
    public enum Kind { TIMEOUT, TRANSIENT, THROTTLED, REJECTED, INVALID_RESPONSE, INTERRUPTED }

    private final Kind kind;
    private final Duration retryAfter;

    public ImageAnalysisFailure(Kind kind) {
        this(kind, null);
    }

    public ImageAnalysisFailure(Kind kind, Duration retryAfter) {
        super("Image provider failure: " + kind.name());
        this.kind = kind;
        this.retryAfter = retryAfter;
    }

    public Kind kind() {
        return kind;
    }

    public Duration retryAfter() {
        return retryAfter;
    }
}
