package org.huellamap.search.application;

import java.util.Objects;

/** Where an event was read from: a partition of the Reports event log and its offset. */
public record SourcePosition(String topic, int partition, long offset) {

    public SourcePosition {
        Objects.requireNonNull(topic, "topic");
        if (partition < 0 || offset < 0) {
            throw new IllegalArgumentException("Partition and offset cannot be negative.");
        }
    }

    public SourcePartition sourcePartition() {
        return new SourcePartition(topic, partition);
    }

    /** The position a consumer has after handling this event. */
    public long nextOffset() {
        return offset + 1;
    }

    public record SourcePartition(String topic, int partition) {
        public SourcePartition {
            Objects.requireNonNull(topic, "topic");
        }
    }
}
