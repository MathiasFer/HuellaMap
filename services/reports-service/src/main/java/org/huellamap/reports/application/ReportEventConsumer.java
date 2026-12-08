package org.huellamap.reports.application;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.infrastructure.N8nWebhookClient;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

import java.time.Instant;

@Component
public class ReportEventConsumer {
    private static final org.slf4j.Logger LOGGER = org.slf4j.LoggerFactory.getLogger(ReportEventConsumer.class);

    private final ObjectMapper objectMapper;
    private final ReportRepository repository;
    private final N8nWebhookClient webhook;
    private final int maxAttempts;
    private final long retryDelayMs;
    private final long failedEventRetryMs;

    public ReportEventConsumer(
            ObjectMapper objectMapper,
            ReportRepository repository,
            N8nWebhookClient webhook,
            @Value("${huellamap.events.max-attempts:5}") int maxAttempts,
            @Value("${huellamap.events.retry-delay-ms:2000}") long retryDelayMs,
            @Value("${huellamap.events.failed-event-retry-ms:60000}") long failedEventRetryMs) {
        this.objectMapper = objectMapper;
        this.repository = repository;
        this.webhook = webhook;
        this.maxAttempts = Math.max(1, maxAttempts);
        this.retryDelayMs = Math.max(0, retryDelayMs);
        this.failedEventRetryMs = Math.max(1, failedEventRetryMs);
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
                    "Invalid report event: " + exception.getOriginalMessage(), null);
            LOGGER.warn("Invalid report event stored for manual inspection; it has no retry schedule.");
            return;
        }
        if (repository.hasProcessedEvent(event.eventId())) {
            repository.resolveFailedEvent(event.eventId());
            return;
        }

        RuntimeException lastFailure = null;
        for (int attempt = 1; attempt <= maxAttempts; attempt++) {
            try {
                webhook.forward(event);
            } catch (RuntimeException exception) {
                lastFailure = exception;
                if (attempt < maxAttempts) {
                    if (!sleep(retryDelayMs)) {
                        throw new IllegalStateException(
                                "Interrupted while retrying the internal n8n webhook.", exception);
                    }
                }
                continue;
            }
            // If the database is unavailable here, the Kafka offset is not committed and the
            // broker redelivers the event. The n8n receiver deduplicates by eventId.
            repository.markEventProcessed(event.eventId());
            return;
        }

        repository.recordFailedEvent(event.eventId(), event.eventType(), message,
                lastFailure == null ? "Unknown webhook failure." : lastFailure.getMessage(),
                Instant.now().plusMillis(failedEventRetryMs));
        LOGGER.warn("Report event {} moved to failed_event after {} attempts; recovery will retry it.",
                event.eventId(), maxAttempts);
    }

    private static boolean sleep(long millis) {
        if (millis <= 0) return true;
        try {
            Thread.sleep(millis);
            return true;
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            return false;
        }
    }
}
