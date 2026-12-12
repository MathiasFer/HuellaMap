package org.huellamap.analytics.adapter.in.kafka;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import org.huellamap.analytics.domain.ProcessingOutcome;

import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Micrometer instruments of the consumer:
 * {@code analytics.events.processed{outcome}}, {@code analytics.consumer.failures{category,kind}},
 * {@code analytics.quarantine.stored{reason}}, {@code analytics.consumer.lag{partition}} and
 * {@code analytics.consumer.paused.partitions}.
 */
public class ConsumerMetrics {
    private final MeterRegistry registry;
    private final ConsumerProgress progress;
    private final Set<Integer> lagGauges = ConcurrentHashMap.newKeySet();

    public ConsumerMetrics(MeterRegistry registry, ConsumerProgress progress) {
        this.registry = registry;
        this.progress = progress;
        Gauge.builder("analytics.consumer.paused.partitions", progress, p -> p.pausedPartitions().size())
                .description("Partitions paused after exhausting retries").register(registry);
    }

    public void processed(ProcessingOutcome outcome) {
        Counter.builder("analytics.events.processed").tag("outcome", outcome.name()).register(registry).increment();
    }

    public void failed(Throwable failure) {
        Counter.builder("analytics.consumer.failures")
                .tag("category", FailureClassifier.category(failure))
                .tag("kind", FailureClassifier.kind(failure).name())
                .register(registry).increment();
    }

    public void quarantined(String reason) {
        Counter.builder("analytics.quarantine.stored").tag("reason", reason).register(registry).increment();
    }

    public void lag(int partition, long records) {
        progress.recordLag(partition, records);
        if (lagGauges.add(partition)) {
            Gauge.builder("analytics.consumer.lag", progress, p -> p.lagByPartition().get(partition).get())
                    .tag("partition", Integer.toString(partition))
                    .description("Records behind the end of the Reports event log").register(registry);
        }
    }
}
