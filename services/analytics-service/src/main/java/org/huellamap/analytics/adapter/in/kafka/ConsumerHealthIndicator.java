package org.huellamap.analytics.adapter.in.kafka;

import org.springframework.boot.actuate.health.Health;
import org.springframework.boot.actuate.health.HealthIndicator;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.listener.MessageListenerContainer;

import java.util.Map;
import java.util.TreeMap;

/**
 * Whether the projection is keeping up. Exposed in the {@code consumer} health group and kept out
 * of readiness: indicators keep being served from PostgreSQL while the consumer retries.
 */
public class ConsumerHealthIndicator implements HealthIndicator {
    private final KafkaListenerEndpointRegistry registry;
    private final ConsumerProgress progress;
    private final boolean enabled;
    private final int failureThreshold;

    public ConsumerHealthIndicator(KafkaListenerEndpointRegistry registry, ConsumerProgress progress,
                                   boolean enabled, int failureThreshold) {
        this.registry = registry;
        this.progress = progress;
        this.enabled = enabled;
        this.failureThreshold = failureThreshold;
    }

    @Override
    public Health health() {
        if (!enabled) {
            return Health.up().withDetail("consumer", "disabled").build();
        }
        MessageListenerContainer container = registry.getListenerContainer(ReportEventListener.LISTENER_ID);
        boolean running = container != null && container.isRunning();
        Map<String, String> paused = new TreeMap<>();
        progress.pausedPartitions().forEach((partition, until) -> paused.put(partition.toString(), until.toString()));
        Health.Builder builder = running && paused.isEmpty() && progress.consecutiveFailures() < failureThreshold
                ? Health.up()
                : Health.outOfService();
        builder.withDetail("running", running)
                .withDetail("pausedPartitions", paused)
                .withDetail("consecutiveFailures", progress.consecutiveFailures())
                .withDetail("lag", progress.totalLag());
        if (progress.lastSuccess() != null) {
            builder.withDetail("lastSuccess", progress.lastSuccess().toString());
        }
        if (progress.lastFailure() != null) {
            builder.withDetail("lastFailure", progress.lastFailure());
        }
        return builder.build();
    }
}
