package org.huellamap.reports.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.infrastructure.N8nWebhookClient;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.huellamap.reports.infrastructure.ReportRepository.FailureKind;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/**
 * Durable recovery for n8n deliveries that failed on the Kafka path. Rows are claimed with a lease,
 * retried under {@link N8nRetryPolicy} and either resolved or dead-lettered. A dead letter is never
 * retried automatically; the operator runbook re-schedules it after the cause is fixed.
 */
@Component
@ConditionalOnProperty(name = "huellamap.events.consumer-enabled", havingValue = "true")
public class FailedEventRecovery {
    private static final org.slf4j.Logger LOGGER = org.slf4j.LoggerFactory.getLogger(FailedEventRecovery.class);

    private final ObjectMapper objectMapper;
    private final ReportRepository repository;
    private final N8nWebhookClient webhook;
    private final N8nRetryPolicy policy;
    private final int batchSize;

    public FailedEventRecovery(
            ObjectMapper objectMapper,
            ReportRepository repository,
            N8nWebhookClient webhook,
            N8nRetryPolicy policy,
            @Value("${huellamap.events.recovery-batch-size:20}") int batchSize) {
        this.objectMapper = objectMapper;
        this.repository = repository;
        this.webhook = webhook;
        this.policy = policy;
        this.batchSize = Math.max(1, batchSize);
    }

    @Scheduled(fixedDelayString = "${huellamap.events.recovery-delay-ms:30000}")
    public void recoverDue() {
        repository.claimFailedEvents(batchSize).forEach(this::recover);
    }

    void recover(ReportRepository.FailedEventRecord failed) {
        ReportEventEnvelope event;
        try {
            event = objectMapper.readValue(failed.payload(), ReportEventEnvelope.class);
        } catch (Exception exception) {
            repository.recordRetryFailure(failed.id(), "Stored event cannot be parsed.", FailureKind.MALFORMED,
                    failed.attempts(), failed.unavailableRetries(), null);
            LOGGER.error("Stored failed event {} cannot be parsed and was dead-lettered.", failed.id());
            return;
        }
        if (event.eventId() == null) {
            repository.recordRetryFailure(failed.id(), "Stored event has no eventId.", FailureKind.MALFORMED,
                    failed.attempts(), failed.unavailableRetries(), null);
            LOGGER.error("Stored failed event {} has no eventId and was dead-lettered.", failed.id());
            return;
        }
        if (repository.hasProcessedEvent(event.eventId())) {
            repository.markFailedEventResolved(failed.id());
            return;
        }
        try {
            webhook.forward(event);
        } catch (RuntimeException exception) {
            N8nRetryPolicy.Decision decision =
                    policy.afterFailure(exception, failed.attempts(), failed.unavailableRetries());
            repository.recordRetryFailure(failed.id(), exception.getMessage(), decision.kind(),
                    decision.attempts(), decision.unavailableRetries(), decision.nextAttemptAt());
            if (decision.deadLettered()) {
                LOGGER.error("Report event {} dead-lettered after {} attempt(s): {}: {}",
                        event.eventId(), decision.attempts(), decision.kind(), exception.getMessage());
            } else {
                LOGGER.warn("Report event {} retry failed ({}: {}; attempt {} of {}); next attempt at {}.",
                        event.eventId(), decision.kind(), exception.getMessage(), decision.attempts(),
                        policy.maxAttempts(), decision.nextAttemptAt());
            }
            return;
        }
        repository.markEventProcessed(event.eventId());
        LOGGER.info("Recovered report event {} after {} failed attempt(s) and {} unavailable retries.",
                event.eventId(), failed.attempts(), failed.unavailableRetries());
    }
}
