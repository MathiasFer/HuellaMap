package org.huellamap.analytics.application;

import java.util.Objects;

/** Where an event was read from: its Kafka coordinates. */
public record SourcePosition(String topic, int partition, long offset) {
    public SourcePosition {
        Objects.requireNonNull(topic, "topic");
        if (partition < 0 || offset < 0) {
            throw new IllegalArgumentException("partition and offset must not be negative.");
        }
    }
}
