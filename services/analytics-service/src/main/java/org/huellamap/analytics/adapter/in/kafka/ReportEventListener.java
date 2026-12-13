package org.huellamap.analytics.adapter.in.kafka;

import org.apache.kafka.clients.consumer.Consumer;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.TopicPartition;
import org.huellamap.analytics.application.SourcePosition;
import org.huellamap.analytics.application.port.in.ProjectReportEventUseCase;
import org.huellamap.analytics.domain.ProcessingOutcome;
import org.huellamap.analytics.domain.ReportEvent;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.annotation.KafkaListener;

/**
 * Kafka entry point, consumer group {@code analytics-service}. The container commits each record's
 * offset only after this method returns (AckMode.RECORD), that is after the projection
 * transaction committed; failures go to the error handler ({@link QuarantineRecoverer}).
 */
public class ReportEventListener {
    public static final String LISTENER_ID = "analytics-report-events";
    private static final Logger LOGGER = LoggerFactory.getLogger(ReportEventListener.class);

    private final ReportEventTranslator translator;
    private final ProjectReportEventUseCase projector;
    private final ConsumerProgress progress;
    private final ConsumerMetrics metrics;

    public ReportEventListener(ReportEventTranslator translator, ProjectReportEventUseCase projector,
                               ConsumerProgress progress, ConsumerMetrics metrics) {
        this.translator = translator;
        this.projector = projector;
        this.progress = progress;
        this.metrics = metrics;
    }

    @KafkaListener(
            id = LISTENER_ID,
            topics = "${huellamap.analytics.events.topic}",
            groupId = "${huellamap.analytics.events.group-id}",
            autoStartup = "${huellamap.analytics.consumer.enabled}",
            containerFactory = "reportEventContainerFactory")
    public void onMessage(ConsumerRecord<String, String> record, Consumer<?, ?> consumer) {
        ReportEvent event = translator.translate(record.key(), record.value());
        ProcessingOutcome outcome = projector.project(event,
                new SourcePosition(record.topic(), record.partition(), record.offset()),
                Payloads.fingerprint(record.value()));
        progress.recordSuccess();
        metrics.processed(outcome);
        consumer.currentLag(new TopicPartition(record.topic(), record.partition()))
                .ifPresent(lag -> metrics.lag(record.partition(), lag));
        if (outcome == ProcessingOutcome.APPLIED || outcome == ProcessingOutcome.DUPLICATE) {
            LOGGER.debug("Report event {} {} at {}-{}@{}", event.eventId(), outcome,
                    record.topic(), record.partition(), record.offset());
        } else {
            LOGGER.info("Report event {} ({}) for report {} was {} at {}-{}@{}", event.eventId(), event.eventType(),
                    event.reportId(), outcome, record.topic(), record.partition(), record.offset());
        }
    }
}
