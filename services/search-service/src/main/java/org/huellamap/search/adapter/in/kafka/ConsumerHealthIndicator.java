package org.huellamap.search.adapter.in.kafka;

import org.springframework.boot.actuate.health.Health;
import org.springframework.boot.actuate.health.HealthIndicator;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.listener.MessageListenerContainer;

/**
 * Reports whether the projection is keeping up. It is exposed in the {@code consumer} health
 * group and deliberately kept out of readiness: searches keep working from the existing index
 * while the consumer retries.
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
        boolean suspended = progress.suspendedUntil() != null;
        Health.Builder builder = running && !suspended && progress.consecutiveFailures() < failureThreshold
                ? Health.up()
                : Health.outOfService();
        builder.withDetail("running", running)
                .withDetail("suspended", suspended)
                .withDetail("consecutiveFailures", progress.consecutiveFailures())
                .withDetail("lag", progress.totalLag());
        if (suspended) {
            builder.withDetail("resumesAt", progress.suspendedUntil().toString());
        }
        if (progress.lastSuccess() != null) {
            builder.withDetail("lastSuccess", progress.lastSuccess().toString());
        }
        if (progress.lastFailure() != null) {
            builder.withDetail("lastFailure", progress.lastFailure());
        }
        return builder.build();
    }
}
