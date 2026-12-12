package org.huellamap.analytics.adapter.in.kafka;

import org.apache.kafka.common.TopicPartition;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.listener.MessageListenerContainer;
import org.springframework.scheduling.TaskScheduler;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;

/**
 * Explicit recovery strategy after retries are exhausted on a transient failure: only the failing
 * partition is paused, for a fixed period, and then resumed on the same uncommitted record. Other
 * partitions keep flowing, so one bad partition does not hold back the rest.
 */
public class PartitionRecovery {
    private static final Logger LOGGER = LoggerFactory.getLogger(PartitionRecovery.class);

    private final KafkaListenerEndpointRegistry registry;
    private final TaskScheduler scheduler;
    private final ConsumerProgress progress;
    private final Duration pause;
    private final Clock clock;

    public PartitionRecovery(KafkaListenerEndpointRegistry registry, TaskScheduler scheduler,
                             ConsumerProgress progress, Duration pause, Clock clock) {
        this.registry = registry;
        this.scheduler = scheduler;
        this.progress = progress;
        this.pause = pause;
        this.clock = clock;
    }

    public void suspend(TopicPartition partition, Throwable cause) {
        MessageListenerContainer container = registry.getListenerContainer(ReportEventListener.LISTENER_ID);
        if (container == null) {
            return;
        }
        Instant resumeAt = clock.instant().plus(pause);
        progress.paused(partition.partition(), resumeAt);
        container.pausePartition(partition);
        LOGGER.error("Partition {} paused until {} after exhausting retries ({}).", partition, resumeAt,
                FailureClassifier.category(cause));
        scheduler.schedule(() -> {
            container.resumePartition(partition);
            progress.resumed(partition.partition());
            LOGGER.info("Partition {} resumed; retrying its uncommitted record.", partition);
        }, resumeAt);
    }
}
