package org.huellamap.reports.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.infrastructure.N8nWebhookClient;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.Instant;

/**
 * Durable recovery for events that exhausted the bounded webhook retries. The failed event is
 * stored in PostgreSQL and retried with capped exponential backoff, so an n8n outage does not
 * lose the event and does not block the Kafka partition indefinitely.
 */
@Component
@ConditionalOnProperty(name = "huellamap.events.consumer-enabled", havingValue = "true")
public class FailedEventRecovery {
    private static final org.slf4j.Logger LOGGER = org.slf4j.LoggerFactory.getLogger(FailedEventRecovery.class);

    private final ObjectMapper objectMapper;
    private final ReportRepository repository;
    private final N8nWebhookClient webhook;
    private final long baseBackoffMs;
    private final long maxBackoffMs;

    public FailedEventRecovery(
            ObjectMapper objectMapper,
            ReportRepository repository,
            N8nWebhookClient webhook,
            @Value("${huellamap.events.failed-event-retry-ms:60000}") long baseBackoffMs,
            @Value("${huellamap.events.failed-event-max-backoff-ms:900000}") long maxBackoffMs) {
        this.objectMapper = objectMapper;
        this.repository = repository;
        this.webhook = webhook;
        this.baseBackoffMs = Math.max(1, baseBackoffMs);
        this.maxBackoffMs = Math.max(this.baseBackoffMs, maxBackoffMs);
    }

    @Scheduled(fixedDelayString = "${huellamap.events.recovery-delay-ms:30000}")
    public void recoverOne() {
        repository.claimFailedEvent().ifPresent(this::recover);
    }

    void recover(ReportRepository.FailedEventRecord failed) {
        ReportEventEnvelope event;
        try {
            event = objectMapper.readValue(failed.payload(), ReportEventEnvelope.class);
        } catch (Exception exception) {
            repository.markFailedEventResolved(failed.id());
            LOGGER.error("Stored failed event {} cannot be parsed and was closed for inspection.", failed.id());
            return;
        }
        if (event.eventId() == null) {
            repository.markFailedEventResolved(failed.id());
            LOGGER.error("Stored failed event {} has no eventId and was closed for inspection.", failed.id());
            return;
        }
        try {
            if (repository.hasProcessedEvent(event.eventId())) {
                repository.markFailedEventResolved(failed.id());
                return;
            }
            webhook.forward(event);
            repository.markEventProcessed(event.eventId());
            repository.markFailedEventResolved(failed.id());
            LOGGER.info("Recovered report event {} after {} failed attempts.", event.eventId(), failed.attempts());
        } catch (RuntimeException exception) {
            long backoff = backoffFor(failed.attempts());
            repository.rescheduleFailedEvent(failed.id(), exception.getMessage(),
                    Instant.now().plusMillis(backoff));
            LOGGER.warn("Report event {} recovery failed; next attempt in {} ms.", event.eventId(), backoff);
        }
    }

    private long backoffFor(int attempts) {
        int exponent = Math.min(Math.max(attempts - 1, 0), 20);
        return Math.min(maxBackoffMs, baseBackoffMs * (1L << exponent));
    }
}
