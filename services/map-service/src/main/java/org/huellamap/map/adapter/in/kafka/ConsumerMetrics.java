package org.huellamap.map.adapter.in.kafka;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import org.huellamap.map.domain.ProcessingOutcome;

import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Micrometer instruments of the consumer:
 * {@code map.events.processed{outcome}}, {@code map.consumer.failures{category,kind}},
 * {@code map.quarantine.stored{reason}}, {@code map.consumer.lag{partition}} and
 * {@code map.consumer.paused.partitions}.
 */
public class ConsumerMetrics {
    private final MeterRegistry registry;
    private final ConsumerProgress progress;
    private final Set<Integer> lagGauges = ConcurrentHashMap.newKeySet();

    public ConsumerMetrics(MeterRegistry registry, ConsumerProgress progress) {
        this.registry = registry;
        this.progress = progress;
        Gauge.builder("map.consumer.paused.partitions", progress, p -> p.pausedPartitions().size())
                .description("Partitions paused after exhausting retries").register(registry);
    }

    public void processed(ProcessingOutcome outcome) {
        Counter.builder("map.events.processed").tag("outcome", outcome.name()).register(registry).increment();
    }

    public void failed(Throwable failure) {
        Counter.builder("map.consumer.failures")
                .tag("category", FailureClassifier.category(failure))
                .tag("kind", FailureClassifier.kind(failure).name())
                .register(registry).increment();
    }

    public void quarantined(String reason) {
        Counter.builder("map.quarantine.stored").tag("reason", reason).register(registry).increment();
    }

    public void lag(int partition, long records) {
        progress.recordLag(partition, records);
        if (lagGauges.add(partition)) {
            Gauge.builder("map.consumer.lag", progress, p -> p.lagByPartition().get(partition).get())
                    .tag("partition", Integer.toString(partition))
                    .description("Records behind the end of the Reports event log").register(registry);
        }
    }
}
