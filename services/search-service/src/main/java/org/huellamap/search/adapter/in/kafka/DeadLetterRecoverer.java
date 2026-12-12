package org.huellamap.search.adapter.in.kafka;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.huellamap.search.application.InvalidReportEventException;
import org.huellamap.search.application.SourcePosition;
import org.huellamap.search.application.port.in.ProjectReportEventUseCase;
import org.huellamap.search.domain.Fingerprints;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.listener.ConsumerRecordRecoverer;

import java.nio.charset.StandardCharsets;

/**
 * Called by the error handler when a record cannot be processed: immediately for permanent
 * failures, after the bounded retries for transient ones.
 *
 * <p>Permanent: the record is quarantined (coordinates, event id, reason and a hash of the body;
 * never the body) and only then is the offset committed. If storing fails the exception
 * propagates and the offset stays uncommitted.
 *
 * <p>Transient: the consumer is suspended and this method throws, so the offset is not
 * committed and the record is retried after the pause.
 */
public class DeadLetterRecoverer implements ConsumerRecordRecoverer {
    private static final Logger LOGGER = LoggerFactory.getLogger(DeadLetterRecoverer.class);

    private final ProjectReportEventUseCase projector;
    private final ObjectMapper objectMapper;
    private final ConsumerRecovery recovery;
    private final ConsumerMetrics metrics;

    public DeadLetterRecoverer(ProjectReportEventUseCase projector, ObjectMapper objectMapper,
                               ConsumerRecovery recovery, ConsumerMetrics metrics) {
        this.projector = projector;
        this.objectMapper = objectMapper;
        this.recovery = recovery;
        this.metrics = metrics;
    }

    @Override
    public void accept(ConsumerRecord<?, ?> record, Exception exception) {
        if (FailureClassifier.kind(exception) == FailureClassifier.Kind.TRANSIENT) {
            if (recovery != null) {
                recovery.suspend(exception);
            }
            throw new ConsumerSuspendedException(exception);
        }
        InvalidReportEventException invalid = FailureClassifier.find(exception, InvalidReportEventException.class);
        String payload = record.value() == null ? null : record.value().toString();
        projector.quarantine(new SourcePosition(record.topic(), record.partition(), record.offset()),
                eventId(payload), invalid.reasonCode(), invalid.getMessage(), payloadBytes(payload), hash(payload));
        if (metrics != null) {
            metrics.quarantined(invalid.reasonCode());
        }
        LOGGER.warn("Report event at {}-{}@{} quarantined as {}; the consumer continues.",
                record.topic(), record.partition(), record.offset(), invalid.reasonCode());
    }

    public static Integer payloadBytes(String payload) {
        return payload == null ? null : payload.getBytes(StandardCharsets.UTF_8).length;
    }

    public static String hash(String payload) {
        return payload == null ? null : Fingerprints.sha256(payload);
    }

    private String eventId(String payload) {
        if (payload == null) {
            return null;
        }
        try {
            JsonNode node = objectMapper.readTree(payload).path("eventId");
            String value = node.isTextual() ? node.asText() : null;
            // Only a UUID is kept; anything else could be arbitrary content from the message.
            return value != null && value.matches("[0-9a-fA-F-]{36}") ? value : null;
        } catch (Exception ignored) {
            return null;
        }
    }

    /** Signals the error handler that the record must be retried later and not committed. */
    public static class ConsumerSuspendedException extends RuntimeException {
        public ConsumerSuspendedException(Throwable cause) {
            super("Retries exhausted; consumption suspended without committing the record.", cause);
        }
    }
}
