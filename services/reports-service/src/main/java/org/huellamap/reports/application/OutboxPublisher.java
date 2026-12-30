package org.huellamap.reports.application;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.networknt.schema.JsonSchema;
import com.networknt.schema.JsonSchemaFactory;
import com.networknt.schema.SchemaValidatorsConfig;
import com.networknt.schema.SpecVersion;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

@Component
@ConditionalOnProperty(name = "huellamap.events.outbox-enabled", havingValue = "true", matchIfMissing = true)
public class OutboxPublisher {
    private static final org.slf4j.Logger LOGGER = org.slf4j.LoggerFactory.getLogger(OutboxPublisher.class);
    /** The other scheduled tasks share the thread. */
    static final int MAXIMUM_PER_RUN = 200;
    private final ReportRepository repository;
    private final KafkaTemplate<String, String> kafka;
    private final ObjectMapper objectMapper;
    private final String topic;
    private final int maxAttempts;
    private final JsonSchema legacySchema;
    private final JsonSchema currentSchema;

    public OutboxPublisher(
            ReportRepository repository,
            KafkaTemplate<String, String> kafka,
            ObjectMapper objectMapper,
            @Value("${huellamap.events.topic}") String topic,
            @Value("${huellamap.events.outbox-max-attempts:360}") int maxAttempts) {
        if (maxAttempts < 1) {
            throw new IllegalArgumentException("Outbox attempts must be positive.");
        }
        this.repository = repository;
        this.kafka = kafka;
        this.objectMapper = objectMapper;
        this.topic = topic;
        this.maxAttempts = maxAttempts;
        this.legacySchema = schema(1);
        this.currentSchema = schema(2);
    }

    private static JsonSchema schema(int version) {
        try (var source = OutboxPublisher.class.getResourceAsStream("/schemas/reports-v" + version + ".json")) {
            return JsonSchemaFactory.getInstance(SpecVersion.VersionFlag.V202012).getSchema(source,
                    SchemaValidatorsConfig.builder().formatAssertionsEnabled(true).build());
        } catch (IOException exception) {
            throw new IllegalStateException("Unable to load the Reports event contract.", exception);
        }
    }

    /** One event for each run would hold back every report behind a batch. A transient failure waits for the next run. */
    @Scheduled(fixedDelayString = "${huellamap.events.outbox-delay-ms:2000}")
    public void publishPending() {
        int processed = 0;
        while (processed < MAXIMUM_PER_RUN && publishOne()) {
            processed++;
        }
    }

    /** @return whether draining can continue after publication or quarantine */
    public boolean publishOne() {
        return repository.claimOutboxRecord().map(this::publish).orElse(false);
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

    private boolean publish(ReportRepository.OutboxRecord record) {
        if (record.attempts() > maxAttempts) {
            repository.markOutboxFailure(record, "DELIVERY_OUTCOME_UNKNOWN", true);
            LOGGER.warn("Report event {} was parked after an unconfirmed final delivery attempt.", record.id());
            return true;
        }
        final String message;
        try {
            JsonNode payload = objectMapper.readTree(record.payload());
            JsonNode version = payload.path("schemaVersion");
            JsonSchema schema = legacySchema;
            if (!version.isMissingNode()) {
                if (!version.isIntegralNumber() || !version.canConvertToInt()) {
                    return quarantine(record);
                }
                schema = switch (version.intValue()) {
                    case 1 -> legacySchema;
                    case 2 -> currentSchema;
                    default -> null;
                };
            }
            if (schema == null || !payload.path("reportId").asText().equals(record.aggregateId().toString())) {
                return quarantine(record);
            }
            message = objectMapper.writeValueAsString(new ReportEventEnvelope(
                    record.id(), record.aggregateId(), record.eventType(), occurredAt(record, payload), payload));
            if (!schema.validate(objectMapper.readTree(message)).isEmpty()) {
                return quarantine(record);
            }
        } catch (JsonProcessingException | DateTimeParseException exception) {
            return quarantine(record);
        }

        try {
            kafka.send(topic, record.aggregateId().toString(), message).get(10, TimeUnit.SECONDS);
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            return false;
        } catch (TimeoutException exception) {
            // The producer future may still complete. Keep the claim until the producer deadline has passed.
            LOGGER.warn("Report event {} acknowledgement timed out. Its claim remains active.", record.id());
            return false;
        } catch (ExecutionException | org.apache.kafka.common.KafkaException
                 | org.springframework.kafka.KafkaException exception) {
            boolean terminal = record.attempts() >= maxAttempts;
            repository.markOutboxFailure(record, exception.getClass().getSimpleName(), terminal);
            LOGGER.warn("Report event {} publication failed. Parked: {}.", record.id(), terminal);
            return terminal;
        }
        repository.markOutboxPublished(record);
        return true;
    }

    private boolean quarantine(ReportRepository.OutboxRecord record) {
        repository.markOutboxFailure(record, "INVALID_EVENT_CONTRACT", true);
        LOGGER.warn("Report event {} was parked because it violates its event contract.", record.id());
        return true;
    }
}
