package org.huellamap.reports.application;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.infrastructure.N8nWebhookClient;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.huellamap.reports.infrastructure.ReportRepository.FailureKind;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

/**
 * Kafka-to-n8n adapter. One inline delivery per record keeps the partition moving; failures are
 * handed to the durable {@code failed_event} schedule that {@link FailedEventRecovery} drains.
 */
@Component
public class ReportEventConsumer {
    private static final org.slf4j.Logger LOGGER = org.slf4j.LoggerFactory.getLogger(ReportEventConsumer.class);

    private final ObjectMapper objectMapper;
    private final ReportRepository repository;
    private final N8nWebhookClient webhook;
    private final N8nRetryPolicy policy;

    public ReportEventConsumer(
            ObjectMapper objectMapper,
            ReportRepository repository,
            N8nWebhookClient webhook,
            N8nRetryPolicy policy) {
        this.objectMapper = objectMapper;
        this.repository = repository;
        this.webhook = webhook;
        this.policy = policy;
    }

    @KafkaListener(
            topics = "${huellamap.events.topic}",
            groupId = "reports-n8n-adapter",
            autoStartup = "${huellamap.events.consumer-enabled:false}")
    public void consume(String message) {
        ReportEventEnvelope event;
        try {
            event = objectMapper.readValue(message, ReportEventEnvelope.class);
        } catch (JsonProcessingException exception) {
            repository.recordFailedEvent(null, null, message,
                    "Invalid report event: " + exception.getOriginalMessage(), FailureKind.MALFORMED, 0, null);
            LOGGER.warn("Invalid report event dead-lettered for manual inspection.");
            return;
        }
        if (event.eventId() == null || event.aggregateId() == null || event.eventType() == null) {
            repository.recordFailedEvent(null, event.eventType(), message,
                    "Report event without eventId, aggregateId or eventType.", FailureKind.MALFORMED, 0, null);
            LOGGER.warn("Report event without identity dead-lettered for manual inspection.");
            return;
        }
        if (repository.hasProcessedEvent(event.eventId())) {
            repository.resolveFailedEvent(event.eventId());
            return;
        }
        if (repository.hasOpenFailedEvent(event.eventId())) {
            // Redelivered while recovery owns the retry schedule or an operator owns the dead letter.
            return;
        }
        try {
            webhook.forward(event);
        } catch (RuntimeException exception) {
            N8nRetryPolicy.Decision decision = policy.afterFailure(exception, 0, 0);
            repository.recordFailedEvent(event.eventId(), event.eventType(), message, exception.getMessage(),
                    decision.kind(), decision.attempts(), decision.nextAttemptAt());
            if (decision.deadLettered()) {
                LOGGER.warn("Report event {} dead-lettered after {} attempt(s): {}: {}",
                        event.eventId(), decision.attempts(), decision.kind(), exception.getMessage());
            } else {
                LOGGER.warn("Report event {} delivery failed ({}: {}); retry scheduled at {}.",
                        event.eventId(), decision.kind(), exception.getMessage(), decision.nextAttemptAt());
            }
            return;
        }
        // If the database is unavailable here, the Kafka offset is not committed and the broker
        // redelivers the event. n8n answers the redelivery as a duplicate without a second effect.
        repository.markEventProcessed(event.eventId());
    }
}
