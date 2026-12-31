package org.huellamap.map.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.binder.cache.CaffeineCacheMetrics;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.huellamap.map.adapter.in.kafka.ConsumerHealthIndicator;
import org.huellamap.map.adapter.in.kafka.ConsumerMetrics;
import org.huellamap.map.adapter.in.kafka.ConsumerProgress;
import org.huellamap.map.adapter.in.kafka.PartitionRecovery;
import org.huellamap.map.adapter.in.kafka.QuarantineRecoverer;
import org.huellamap.map.adapter.in.kafka.ReportEventListener;
import org.huellamap.map.adapter.in.kafka.ReportEventTranslator;
import org.huellamap.map.adapter.out.persistence.JdbcMapReader;
import org.huellamap.map.adapter.out.persistence.JdbcQuarantineStore;
import org.huellamap.map.adapter.out.persistence.JdbcReportStore;
import org.huellamap.map.adapter.out.persistence.MaintenanceJob;
import org.huellamap.map.application.InvalidReportEventException;
import org.huellamap.map.application.MapQueryService;
import org.huellamap.map.application.QuarantineStore;
import org.huellamap.map.application.ReportProjectionService;
import org.huellamap.map.domain.DensityPolicy;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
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
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.filter.ShallowEtagHeaderFilter;

import java.time.Clock;

/** Composition root: wires adapters to the application ports. */
@Configuration
@EnableScheduling
public class MapConfiguration {

    static {
        // spring-kafka logs failed records through this formatter: coordinates only, never the value.
        org.springframework.kafka.support.KafkaUtils.setConsumerRecordFormatter(
                record -> record.topic() + "-" + record.partition() + "@" + record.offset());
    }

    @Bean
    Clock clock() {
        return Clock.systemUTC();
    }

    // ---- Use cases and persistence -----------------------------------------------------------

    @Bean
    JdbcReportStore reportStore(JdbcTemplate jdbc) {
        return new JdbcReportStore(jdbc);
    }

    @Bean
    JdbcQuarantineStore quarantineStore(JdbcTemplate jdbc) {
        return new JdbcQuarantineStore(jdbc);
    }

    @Bean
    MapQueryService mapQueryService(NamedParameterJdbcTemplate jdbc, ObjectMapper objectMapper, MapProperties properties,
                                    Clock clock, MeterRegistry registry) {
        MapQueryService service = new MapQueryService(new JdbcMapReader(jdbc, objectMapper, properties.timeZone()),
                new DensityPolicy(properties.minimumAreaReports()), properties.sourceFilterEnabled(), clock,
                properties.cache().lifetime(), properties.cache().maximumItems());
        CaffeineCacheMetrics.monitor(registry, service.cache(), "map.queries");
        return service;
    }

    @Bean
    ReportProjectionService reportProjectionService(JdbcReportStore reports, JdbcQuarantineStore quarantine,
                                                    PlatformTransactionManager transactions, MapQueryService queries,
                                                    Clock clock) {
        return new ReportProjectionService(reports, quarantine, new TransactionTemplate(transactions),
                queries::invalidate, clock);
    }

    @Bean
    MaintenanceJob maintenanceJob(ReportProjectionService projection, JdbcQuarantineStore quarantine,
                                  MapProperties properties) {
        return new MaintenanceJob(projection, quarantine, properties.quarantineRetention());
    }

    // ---- Web --------------------------------------------------------------------------------

    /** Lets clients that refresh periodically receive an empty 304 when nothing changed. */
    @Bean
    FilterRegistrationBean<ShallowEtagHeaderFilter> etagFilter() {
        FilterRegistrationBean<ShallowEtagHeaderFilter> filter = new FilterRegistrationBean<>(new ShallowEtagHeaderFilter());
        filter.addUrlPatterns("/api/map/*");
        return filter;
    }

    // ---- Kafka adapters ----------------------------------------------------------------------

    @Bean
    ReportEventTranslator reportEventTranslator(ObjectMapper objectMapper) {
        return new ReportEventTranslator(objectMapper);
    }

    @Bean
    ConsumerProgress consumerProgress(Clock clock) {
        return new ConsumerProgress(clock);
    }

    @Bean
    ConsumerMetrics consumerMetrics(MeterRegistry registry, ConsumerProgress progress, QuarantineStore quarantine) {
        Gauge.builder("map.quarantine.records", quarantine, QuarantineStore::count)
                .description("Rejected report events").register(registry);
        return new ConsumerMetrics(registry, progress);
    }

    @Bean
    PartitionRecovery partitionRecovery(KafkaListenerEndpointRegistry registry, TaskScheduler scheduler,
                                        ConsumerProgress progress, MapProperties properties, Clock clock) {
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
                                                ConsumerMetrics metrics, MapProperties properties) {
        MapProperties.Retry retry = properties.retry();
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
            MapProperties properties) {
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
    ConsumerHealthIndicator mapConsumerHealthIndicator(KafkaListenerEndpointRegistry registry,
                                                             ConsumerProgress progress, MapProperties properties) {
        return new ConsumerHealthIndicator(registry, progress, properties.consumer().enabled(),
                properties.consumer().failureThreshold());
    }
}
