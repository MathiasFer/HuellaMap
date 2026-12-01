package org.huellamap.reports.application;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.infrastructure.N8nWebhookClient;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class ReportEventConsumer {
    private final ObjectMapper objectMapper;
    private final ReportRepository repository;
    private final N8nWebhookClient webhook;

    public ReportEventConsumer(ObjectMapper objectMapper, ReportRepository repository, N8nWebhookClient webhook) {
        this.objectMapper = objectMapper;
        this.repository = repository;
        this.webhook = webhook;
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
            throw new IllegalArgumentException("Invalid report event in the Kafka topic.", exception);
        }
        if (repository.hasProcessedEvent(event.eventId())) return;
        webhook.forward(event);
        repository.markEventProcessed(event.eventId());
    }
}
