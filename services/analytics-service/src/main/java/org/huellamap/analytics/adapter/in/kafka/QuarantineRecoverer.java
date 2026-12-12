package org.huellamap.analytics.adapter.in.kafka;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.TopicPartition;
import org.huellamap.analytics.application.InvalidReportEventException;
import org.huellamap.analytics.application.SourcePosition;
import org.huellamap.analytics.application.port.in.ProjectReportEventUseCase;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.listener.ConsumerRecordRecoverer;


/**
 * Called by the error handler when a record cannot be processed.
 * <ul>
 *   <li>Permanent failure: the record is quarantined (coordinates, reason, hash and size; never the
 *       body) and only then may the error handler commit its offset. If the quarantine insert
 *       fails, the exception propagates and the offset is not committed.</li>
 *   <li>Transient failure with retries exhausted: its partition is paused and this method throws,
 *       so the record is not committed and is retried when the partition resumes.</li>
 * </ul>
 */
public class QuarantineRecoverer implements ConsumerRecordRecoverer {
    private static final Logger LOGGER = LoggerFactory.getLogger(QuarantineRecoverer.class);

    private final ProjectReportEventUseCase projector;
    private final ObjectMapper objectMapper;
    private final PartitionRecovery recovery;
    private final ConsumerMetrics metrics;

    public QuarantineRecoverer(ProjectReportEventUseCase projector, ObjectMapper objectMapper,
                               PartitionRecovery recovery, ConsumerMetrics metrics) {
        this.projector = projector;
        this.objectMapper = objectMapper;
        this.recovery = recovery;
        this.metrics = metrics;
    }

    @Override
    public void accept(ConsumerRecord<?, ?> record, Exception exception) {
        if (FailureClassifier.kind(exception) == FailureClassifier.Kind.TRANSIENT) {
            if (recovery != null) {
                recovery.suspend(new TopicPartition(record.topic(), record.partition()), exception);
            }
            throw new PartitionSuspendedException(exception);
        }
        InvalidReportEventException invalid = FailureClassifier.find(exception, InvalidReportEventException.class);
        String payload = record.value() == null ? null : record.value().toString();
        // The key is the aggregateId: kept only as a canonical UUID, to verify a later repair.
        projector.quarantine(new SourcePosition(record.topic(), record.partition(), record.offset()),
                Payloads.eventId(objectMapper, payload), Payloads.uuid(record.key()), invalid.reasonCode(),
                invalid.getMessage(), Payloads.fingerprint(payload));
        if (metrics != null) {
            metrics.quarantined(invalid.reasonCode());
        }
        LOGGER.warn("Report event at {}-{}@{} quarantined as {}; the partition continues.",
                record.topic(), record.partition(), record.offset(), invalid.reasonCode());
    }

    /** Tells the error handler that the record must stay uncommitted. */
    public static class PartitionSuspendedException extends RuntimeException {
        public PartitionSuspendedException(Throwable cause) {
            super("Retries exhausted; the partition is paused without committing the record.", cause);
        }
    }
}
