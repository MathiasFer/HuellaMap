package org.huellamap.search.adapter.in.kafka;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.listener.MessageListenerContainer;
import org.springframework.scheduling.TaskScheduler;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;

/**
 * Recovery strategy once the bounded retries of a transient failure are exhausted: pause the
 * listener (the failed record stays uncommitted and is fetched again), report it through health
 * and metrics, and resume after a fixed pause to start a new bounded retry cycle. Consumption
 * never skips the record; an operator sees {@code search.consumer.suspended = 1}.
 */
public class ConsumerRecovery {
    private static final Logger LOGGER = LoggerFactory.getLogger(ConsumerRecovery.class);

    private final KafkaListenerEndpointRegistry registry;
    private final TaskScheduler scheduler;
    private final ConsumerProgress progress;
    private final Duration pause;
    private final Clock clock;

    public ConsumerRecovery(KafkaListenerEndpointRegistry registry, TaskScheduler scheduler,
                            ConsumerProgress progress, Duration pause, Clock clock) {
        this.registry = registry;
        this.scheduler = scheduler;
        this.progress = progress;
        this.pause = pause;
        this.clock = clock;
    }

    public void suspend(Throwable cause) {
        MessageListenerContainer container = registry.getListenerContainer(ReportEventListener.LISTENER_ID);
        if (container == null) {
            return;
        }
        Instant resumeAt = clock.instant().plus(pause);
        progress.suspendedUntil(resumeAt);
        container.pause();
        LOGGER.error("Report events consumer paused until {} after exhausting retries ({}).", resumeAt,
                FailureClassifier.category(cause));
        scheduler.schedule(() -> {
            progress.suspendedUntil(null);
            container.resume();
            LOGGER.info("Report events consumer resumed; retrying the uncommitted record.");
        }, resumeAt);
    }
}
