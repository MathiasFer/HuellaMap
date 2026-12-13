package org.huellamap.analytics.adapter.in.kafka;

import org.apache.kafka.clients.consumer.Consumer;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.KafkaException;
import org.apache.kafka.common.TopicPartition;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.analytics.application.InvalidReportEventException;
import org.huellamap.analytics.application.RecordFingerprint;
import org.huellamap.analytics.application.SourcePosition;
import org.huellamap.analytics.application.port.out.EventLogReader;
import org.springframework.kafka.core.ConsumerFactory;

import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Properties;
import java.util.UUID;

/**
 * Reads a single record by coordinates for quarantine repair. It assigns the partition directly
 * and commits nothing, so it never affects the {@code analytics-service} consumer group.
 */
public class KafkaEventLogReader implements EventLogReader {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    private final ConsumerFactory<String, String> consumerFactory;
    private final ReportEventTranslator translator;
    private final ObjectMapper objectMapper;

    public KafkaEventLogReader(ConsumerFactory<String, String> consumerFactory, ReportEventTranslator translator,
                               ObjectMapper objectMapper) {
        this.consumerFactory = consumerFactory;
        this.translator = translator;
        this.objectMapper = objectMapper;
    }

    @Override
    public RecordedEvent read(SourcePosition position) {
        Properties settings = new Properties();
        settings.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");
        settings.put(ConsumerConfig.MAX_POLL_RECORDS_CONFIG, "1");
        TopicPartition partition = new TopicPartition(position.topic(), position.partition());
        try (Consumer<String, String> consumer = consumerFactory.createConsumer(null, "analytics-repair", null, settings)) {
            consumer.assign(List.of(partition));
            Long start = consumer.beginningOffsets(List.of(partition), TIMEOUT).get(partition);
            Long end = consumer.endOffsets(List.of(partition), TIMEOUT).get(partition);
            if (start == null || end == null) {
                throw new NotRetainedException("The partition no longer exists.");
            }
            if (position.offset() < start || position.offset() >= end) {
                throw new NotRetainedException("Offset " + position.offset() + " is outside the retained range ["
                        + start + ", " + end + ").");
            }
            consumer.seek(partition, position.offset());
            Instant deadline = Instant.now().plus(TIMEOUT);
            while (Instant.now().isBefore(deadline)) {
                for (ConsumerRecord<String, String> record : consumer.poll(Duration.ofMillis(500))) {
                    if (record.offset() == position.offset()) {
                        return translate(record);
                    }
                    if (record.offset() > position.offset()) {
                        // Compacted or transactional gap: the record is gone.
                        throw new NotRetainedException("Offset " + position.offset() + " is no longer in the log.");
                    }
                }
            }
            throw new LogUnavailableException("Timed out reading the record from Kafka.");
        } catch (KafkaException unavailable) {
            // Only the type: client messages may name brokers or configuration.
            throw new LogUnavailableException("Kafka is not available: " + unavailable.getClass().getSimpleName());
        }
    }

    private RecordedEvent translate(ConsumerRecord<String, String> record) {
        RecordFingerprint fingerprint = Payloads.fingerprint(record.value());
        UUID key = Payloads.uuid(record.key());
        UUID eventId = Payloads.eventId(objectMapper, record.value());
        try {
            return new RecordedEvent(translator.translate(record.key(), record.value()), null, fingerprint, key, eventId);
        } catch (InvalidReportEventException invalid) {
            return new RecordedEvent(null, invalid, fingerprint, key, eventId);
        }
    }
}
