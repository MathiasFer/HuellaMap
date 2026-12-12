package org.huellamap.analytics.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.admin.Admin;
import org.springframework.kafka.core.KafkaAdmin;
import org.huellamap.analytics.adapter.in.kafka.KafkaHistoryBoundary;
import org.huellamap.analytics.adapter.in.kafka.ConsumerHealthIndicator;
import org.huellamap.analytics.adapter.in.kafka.ConsumerMetrics;
import org.huellamap.analytics.adapter.in.kafka.ConsumerProgress;
import org.huellamap.analytics.adapter.in.kafka.KafkaEventLogReader;
import org.huellamap.analytics.adapter.in.kafka.PartitionRecovery;
import org.huellamap.analytics.adapter.in.kafka.QuarantineRecoverer;
import org.huellamap.analytics.adapter.in.kafka.ReportEventListener;
import org.huellamap.analytics.adapter.in.kafka.ReportEventTranslator;
import org.huellamap.analytics.adapter.out.persistence.JdbcIndicatorReader;
import org.huellamap.analytics.adapter.out.persistence.JdbcProcessedEvents;
import org.huellamap.analytics.adapter.out.persistence.JdbcQuarantineStore;
import org.huellamap.analytics.adapter.out.persistence.JdbcReportFactsStore;
import org.huellamap.analytics.adapter.out.persistence.JdbcSourceCoverage;
import org.huellamap.analytics.adapter.out.persistence.RetentionJob;
import org.huellamap.analytics.adapter.out.persistence.TransactionalUnitOfWork;
import org.huellamap.analytics.application.IndicatorService;
import org.huellamap.analytics.application.InvalidReportEventException;
import org.huellamap.analytics.application.QuarantineRepairService;
import org.huellamap.analytics.application.ReportProjectionService;
import org.huellamap.analytics.application.port.out.QuarantineStore;
import org.huellamap.analytics.application.port.out.UnitOfWork;
import org.huellamap.analytics.domain.indicator.PrivacyPolicy;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.kafka.config.ConcurrentKafkaListenerContainerFactory;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.core.ConsumerFactory;
import org.springframework.kafka.listener.ContainerProperties;
import org.springframework.kafka.listener.DefaultErrorHandler;
import org.springframework.kafka.listener.RetryListener;
import org.springframework.kafka.support.ExponentialBackOffWithMaxRetries;
import org.springframework.scheduling.TaskScheduler;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.transaction.PlatformTransactionManager;

import java.time.Clock;
import java.time.ZoneId;

/** Composition root: wires adapters to the application ports. */
@Configuration
@EnableScheduling
public class AnalyticsConfiguration {

    static {
        // spring-kafka logs failed records through this formatter: coordinates only, never the value.
        org.springframework.kafka.support.KafkaUtils.setConsumerRecordFormatter(
                record -> record.topic() + "-" + record.partition() + "@" + record.offset());
    }

    @Bean
    Clock clock() {
        return Clock.systemUTC();
    }

    @Bean
    ZoneId analyticsZone(AnalyticsProperties properties) {
        return properties.indicators().timeZone();
    }

    // ---- Persistence adapters --------------------------------------------------------------

    @Bean
    UnitOfWork unitOfWork(PlatformTransactionManager transactions) {
        return new TransactionalUnitOfWork(transactions);
    }

    @Bean
    JdbcQuarantineStore quarantineStore(JdbcTemplate jdbc) {
        return new JdbcQuarantineStore(jdbc);
    }

    @Bean(destroyMethod = "close")
    Admin historyAdmin(KafkaAdmin kafka) {
        return Admin.create(kafka.getConfigurationProperties());
    }

    @Bean
    JdbcIndicatorReader indicatorReader(NamedParameterJdbcTemplate jdbc, ZoneId analyticsZone,
                                        Admin historyAdmin, AnalyticsProperties properties) {
        return new JdbcIndicatorReader(jdbc, analyticsZone,
                new KafkaHistoryBoundary(historyAdmin, properties.events().topic()));
    }

    @Bean
    RetentionJob retentionJob(JdbcTemplate jdbc, AnalyticsProperties properties) {
        AnalyticsProperties.Retention retention = properties.retention();
        return new RetentionJob(jdbc, retention.inbox(), retention.resolvedQuarantine(), retention.openQuarantine());
    }

    // ---- Use cases ---------------------------------------------------------------------------

    @Bean
    ReportProjectionService reportProjectionService(JdbcTemplate jdbc, JdbcQuarantineStore quarantine,
                                                    UnitOfWork unitOfWork) {
        return new ReportProjectionService(new JdbcReportFactsStore(jdbc), new JdbcProcessedEvents(jdbc), quarantine,
                new JdbcSourceCoverage(jdbc), unitOfWork);
    }

    @Bean
    IndicatorService indicatorService(JdbcIndicatorReader reader, UnitOfWork unitOfWork, Clock clock,
                                      AnalyticsProperties properties) {
        return new IndicatorService(reader, unitOfWork, clock,
                new PrivacyPolicy(properties.privacy().minimumGroupSize()),
                properties.indicators().minimumResolutionSample());
    }

    @Bean
    QuarantineRepairService quarantineRepairService(JdbcQuarantineStore quarantine, KafkaEventLogReader eventLog,
                                                    ReportProjectionService projection, UnitOfWork unitOfWork) {
        return new QuarantineRepairService(quarantine, eventLog, projection, unitOfWork);
    }

    // ---- Kafka adapters ----------------------------------------------------------------------

    @Bean
    ReportEventTranslator reportEventTranslator(ObjectMapper objectMapper) {
        return new ReportEventTranslator(objectMapper);
    }

    @Bean
    KafkaEventLogReader kafkaEventLogReader(ConsumerFactory<String, String> consumerFactory, ObjectMapper objectMapper,
                                            ReportEventTranslator translator) {
        return new KafkaEventLogReader(consumerFactory, translator, objectMapper);
    }

    @Bean
    ConsumerProgress consumerProgress(Clock clock) {
        return new ConsumerProgress(clock);
    }

    @Bean
    ConsumerMetrics consumerMetrics(MeterRegistry registry, ConsumerProgress progress, QuarantineStore quarantine) {
        Gauge.builder("analytics.quarantine.open", quarantine, QuarantineStore::countOpen)
                .description("Quarantined events awaiting repair or discard").register(registry);
        return new ConsumerMetrics(registry, progress);
    }

    @Bean
    PartitionRecovery partitionRecovery(KafkaListenerEndpointRegistry registry, TaskScheduler scheduler,
                                        ConsumerProgress progress, AnalyticsProperties properties, Clock clock) {
        return new PartitionRecovery(registry, scheduler, progress, properties.retry().recoveryPause(), clock);
    }

    @Bean
    QuarantineRecoverer quarantineRecoverer(ReportProjectionService projector, ObjectMapper objectMapper,
                                            PartitionRecovery recovery, ConsumerMetrics metrics) {
        return new QuarantineRecoverer(projector, objectMapper, recovery, metrics);
    }

    /**
     * Permanent failures skip retries and are quarantined before the offset is committed.
     * Transient failures get bounded exponential retries; then {@link PartitionRecovery} pauses only
     * that partition without committing, and a new cycle starts when it resumes.
     */
    @Bean
    DefaultErrorHandler reportEventErrorHandler(QuarantineRecoverer recoverer, ConsumerProgress progress,
                                                ConsumerMetrics metrics, AnalyticsProperties properties) {
        AnalyticsProperties.Retry retry = properties.retry();
        ExponentialBackOffWithMaxRetries backOff = new ExponentialBackOffWithMaxRetries(retry.maxRetries());
        backOff.setInitialInterval(retry.initialInterval().toMillis());
        backOff.setMultiplier(retry.multiplier());
        backOff.setMaxInterval(retry.maxInterval().toMillis());
        DefaultErrorHandler handler = new DefaultErrorHandler(recoverer, backOff);
        handler.addNotRetryableExceptions(InvalidReportEventException.class);
        handler.setCommitRecovered(true);
        handler.setRetryListeners(new RetryListener() {
            @Override
            public void failedDelivery(ConsumerRecord<?, ?> record, Exception exception, int deliveryAttempt) {
                progress.recordFailure(exception);
                metrics.failed(exception);
            }
        });
        return handler;
    }

    @Bean
    ConcurrentKafkaListenerContainerFactory<String, String> reportEventContainerFactory(
            ConsumerFactory<String, String> consumerFactory, DefaultErrorHandler reportEventErrorHandler,
            AnalyticsProperties properties) {
        ConcurrentKafkaListenerContainerFactory<String, String> factory = new ConcurrentKafkaListenerContainerFactory<>();
        factory.setConsumerFactory(consumerFactory);
        factory.setCommonErrorHandler(reportEventErrorHandler);
        factory.setConcurrency(properties.consumer().concurrency());
        factory.getContainerProperties().setAckMode(ContainerProperties.AckMode.RECORD);
        return factory;
    }

    @Bean
    ReportEventListener reportEventListener(ReportEventTranslator translator, ReportProjectionService projector,
                                            ConsumerProgress progress, ConsumerMetrics metrics) {
        return new ReportEventListener(translator, projector, progress, metrics);
    }

    @Bean
    ConsumerHealthIndicator analyticsConsumerHealthIndicator(KafkaListenerEndpointRegistry registry,
                                                             ConsumerProgress progress, AnalyticsProperties properties) {
        return new ConsumerHealthIndicator(registry, progress, properties.consumer().enabled(),
                properties.consumer().failureThreshold());
    }
}
