package org.huellamap.reports.application;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

@Component
@ConditionalOnProperty(name = "huellamap.events.outbox-enabled", havingValue = "true", matchIfMissing = true)
public class OutboxPublisher {
    private static final org.slf4j.Logger LOGGER = org.slf4j.LoggerFactory.getLogger(OutboxPublisher.class);
    private final ReportRepository repository;
    private final KafkaTemplate<String, String> kafka;
    private final ObjectMapper objectMapper;
    private final String topic;

    public OutboxPublisher(
            ReportRepository repository,
            KafkaTemplate<String, String> kafka,
            ObjectMapper objectMapper,
            @Value("${huellamap.events.topic}") String topic) {
        this.repository = repository;
        this.kafka = kafka;
        this.objectMapper = objectMapper;
        this.topic = topic;
    }

    @Scheduled(fixedDelayString = "${huellamap.events.outbox-delay-ms:2000}")
    public void publishOne() {
        repository.claimOutboxRecord().ifPresent(record -> publish(record));
    }

    private static Instant occurredAt(ReportRepository.OutboxRecord record, JsonNode payload) {
        if (payload.path("schemaVersion").asInt(1) != 2) {
            return record.queuedAt();
        }
        return switch (record.eventType()) {
            case "ReportCreated" -> Instant.parse(payload.path("report").path("createdAt").asText());
            case "ReportUpdated" -> Instant.parse(payload.path("report").path("updatedAt").asText());
            case "ReportClosed" -> Instant.parse(payload.path("closedAt").asText());
            default -> record.queuedAt();
        };
    }

    private void publish(ReportRepository.OutboxRecord record) {
        try {
            JsonNode payload = objectMapper.readTree(record.payload());
            String message = objectMapper.writeValueAsString(new ReportEventEnvelope(
                    record.id(), record.aggregateId(), record.eventType(), occurredAt(record, payload), payload));
            kafka.send(topic, record.aggregateId().toString(), message).get(10, TimeUnit.SECONDS);
            repository.markOutboxPublished(record.id());
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            repository.markOutboxFailure(record.id(), "Interrupted while publishing Kafka event.");
        } catch (ExecutionException | TimeoutException | JsonProcessingException | java.time.format.DateTimeParseException exception) {
            repository.markOutboxFailure(record.id(), exception.getClass().getSimpleName());
            LOGGER.warn("Report event {} is not published yet; retry will occur.", record.id());
        }
    }
}
