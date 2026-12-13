package org.huellamap.search.adapter.in.kafka;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import org.huellamap.search.domain.ProcessingOutcome;

import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Micrometer instruments for the projection:
 * {@code search.events.processed{outcome}}, {@code search.consumer.failures{category,kind}},
 * {@code search.quarantine.stored{reason}}, {@code search.consumer.lag{partition}} and
 * {@code search.consumer.suspended}.
 */
public class ConsumerMetrics {
    private final MeterRegistry registry;
    private final ConsumerProgress progress;
    private final Set<Integer> lagGauges = ConcurrentHashMap.newKeySet();

    public ConsumerMetrics(MeterRegistry registry, ConsumerProgress progress) {
        this.registry = registry;
        this.progress = progress;
        Gauge.builder("search.consumer.suspended", progress, p -> p.suspendedUntil() == null ? 0 : 1)
                .description("1 while consumption is paused after exhausting retries").register(registry);
    }

    public void processed(ProcessingOutcome outcome) {
        Counter.builder("search.events.processed").tag("outcome", outcome.name()).register(registry).increment();
    }

    public void failed(Throwable failure) {
        Counter.builder("search.consumer.failures")
                .tag("category", FailureClassifier.category(failure))
                .tag("kind", FailureClassifier.kind(failure).name())
                .register(registry).increment();
    }

    public void quarantined(String reason) {
        Counter.builder("search.quarantine.stored").tag("reason", reason).register(registry).increment();
    }

    public void lag(int partition, long records) {
        progress.recordLag(partition, records);
        if (lagGauges.add(partition)) {
            Gauge.builder("search.consumer.lag", progress,
                            p -> p.lagByPartition().get(partition).get())
                    .tag("partition", Integer.toString(partition))
                    .description("Records behind the end of the Reports event log").register(registry);
        }
    }
}
