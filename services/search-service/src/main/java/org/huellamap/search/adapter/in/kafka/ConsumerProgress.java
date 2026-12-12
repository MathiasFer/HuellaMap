package org.huellamap.search.adapter.in.kafka;

import java.time.Clock;
import java.time.Instant;
import java.util.Map;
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
    private final AtomicReference<Instant> suspendedUntil = new AtomicReference<>();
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

    public void suspendedUntil(Instant until) {
        suspendedUntil.set(until);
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

    /** The end of the current recovery pause, or {@code null} when consumption is not suspended. */
    public Instant suspendedUntil() {
        Instant until = suspendedUntil.get();
        return until != null && until.isAfter(clock.instant()) ? until : null;
    }

    public Map<Integer, AtomicLong> lagByPartition() {
        return lag;
    }

    public long totalLag() {
        return lag.values().stream().mapToLong(AtomicLong::get).sum();
    }
}
