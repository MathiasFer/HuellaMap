package org.huellamap.search.adapter.in.kafka;

import org.apache.kafka.clients.consumer.Consumer;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.TopicPartition;
import org.huellamap.search.application.SourcePosition;
import org.huellamap.search.application.port.in.ProjectReportEventUseCase;
import org.huellamap.search.domain.ProcessingOutcome;
import org.huellamap.search.domain.ReportEvent;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.annotation.KafkaListener;

/**
 * Live consumer of {@code reports.events} with its own consumer group.
 *
 * <p>The container acknowledges a record only after this method returns, i.e. after the ledger
 * commit and the index synchronization. Any exception leaves the offset uncommitted; the error
 * handler then quarantines permanent failures or retries transient ones (see
 * {@link DeadLetterRecoverer}).
 */
public class ReportEventListener {
    public static final String LISTENER_ID = "search-report-events";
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
            topics = "${huellamap.search.events.topic}",
            groupId = "${huellamap.search.events.group-id}",
            autoStartup = "${huellamap.search.consumer.enabled}",
            containerFactory = "reportEventContainerFactory")
    public void onMessage(ConsumerRecord<String, String> record, Consumer<?, ?> consumer) {
        ReportEvent event = translator.translate(record.key(), record.value());
        ProcessingOutcome outcome = projector.project(event,
                new SourcePosition(record.topic(), record.partition(), record.offset()));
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
