package org.huellamap.analytics.adapter.in.kafka;

import java.time.Clock;
import java.time.Instant;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

/** Thread-safe consumer state exposed through health and metrics. */
public class ConsumerProgress {
    private final Clock clock;
    private final AtomicReference<Instant> lastSuccess = new AtomicReference<>();
    private final AtomicReference<String> lastFailure = new AtomicReference<>();
    private final AtomicInteger consecutiveFailures = new AtomicInteger();
    private final Map<Integer, Instant> pausedUntil = new ConcurrentHashMap<>();
    private final Map<Integer, AtomicLong> lag = new ConcurrentHashMap<>();

    public ConsumerProgress(Clock clock) {
        this.clock = clock;
    }

    public void recordSuccess() {
        lastSuccess.set(clock.instant());
        consecutiveFailures.set(0);
        lastFailure.set(null);
    }

    public void recordFailure(Throwable failure) {
        consecutiveFailures.incrementAndGet();
        lastFailure.set(FailureClassifier.category(failure));
    }

    public void recordLag(int partition, long records) {
        lag.computeIfAbsent(partition, ignored -> new AtomicLong()).set(records);
    }

    public void paused(int partition, Instant until) {
        pausedUntil.put(partition, until);
    }

    public void resumed(int partition) {
        pausedUntil.remove(partition);
    }

    /** Partitions currently paused after exhausting retries, with the time they resume. */
    public Map<Integer, Instant> pausedPartitions() {
        Instant now = clock.instant();
        Map<Integer, Instant> paused = new TreeMap<>();
        pausedUntil.forEach((partition, until) -> {
            if (until.isAfter(now)) {
                paused.put(partition, until);
            }
        });
        return paused;
    }

    public Instant lastSuccess() {
        return lastSuccess.get();
    }

    public String lastFailure() {
        return lastFailure.get();
    }

    public int consecutiveFailures() {
        return consecutiveFailures.get();
    }

    public Map<Integer, AtomicLong> lagByPartition() {
        return lag;
    }

    public long totalLag() {
        return lag.values().stream().mapToLong(AtomicLong::get).sum();
    }
}
