package org.huellamap.search.config;

import co.elastic.clients.elasticsearch.ElasticsearchClient;
import co.elastic.clients.json.JsonpMapper;
import co.elastic.clients.json.jackson.JacksonJsonpMapper;
import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.core.instrument.MeterRegistry;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.huellamap.search.adapter.in.kafka.ConsumerHealthIndicator;
import org.huellamap.search.adapter.in.kafka.ConsumerMetrics;
import org.huellamap.search.adapter.in.kafka.ConsumerProgress;
import org.huellamap.search.adapter.in.kafka.ConsumerRecovery;
import org.huellamap.search.adapter.in.kafka.DeadLetterRecoverer;
import org.huellamap.search.adapter.in.kafka.KafkaReportEventLog;
import org.huellamap.search.adapter.in.kafka.ReportEventListener;
import org.huellamap.search.adapter.in.kafka.ReportEventTranslator;
import org.huellamap.search.adapter.in.rebuild.IndexRebuildRunner;
import org.huellamap.search.adapter.in.scheduling.IndexSynchronizationJob;
import org.huellamap.search.adapter.out.elasticsearch.ElasticsearchIndexAdmin;
import org.huellamap.search.adapter.out.elasticsearch.ElasticsearchReportIndex;
import org.huellamap.search.adapter.out.persistence.JdbcDeadLetterStore;
import org.huellamap.search.adapter.out.persistence.JdbcGenerationRegistry;
import org.huellamap.search.adapter.out.persistence.JdbcPendingIndexOperations;
import org.huellamap.search.adapter.out.persistence.JdbcProjectionLedger;
import org.huellamap.search.adapter.out.persistence.RetentionJob;
import org.huellamap.search.adapter.out.persistence.TransactionalUnitOfWork;
import org.huellamap.search.application.IndexGenerationService;
import org.huellamap.search.application.IndexSynchronizer;
import org.huellamap.search.application.InvalidReportEventException;
import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.ReportProjectionService;
import org.huellamap.search.application.ReportSearchService;
import org.huellamap.search.application.port.out.DeadLetterStore;
import org.huellamap.search.application.port.out.GenerationRegistry;
import org.huellamap.search.application.port.out.PendingIndexOperations;
import org.huellamap.search.application.port.out.ProjectionLedger;
import org.huellamap.search.application.port.out.UnitOfWork;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.ApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.jdbc.core.JdbcTemplate;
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

import java.time.Clock;

/**
 * Composition root: the only place where adapters are bound to ports. Domain and application
 * classes carry no Spring annotations.
 */
@Configuration
@EnableConfigurationProperties(SearchProperties.class)
public class SearchConfiguration {

    @Bean
    Clock clock() {
        return Clock.systemUTC();
    }

    /** Uses the Boot ObjectMapper (java.time support) for Elasticsearch documents. */
    @Bean
    JsonpMapper jsonpMapper(ObjectMapper objectMapper) {
        return new JacksonJsonpMapper(objectMapper.copy().setSerializationInclusion(JsonInclude.Include.NON_NULL));
    }

    // ---- Outbound adapters -------------------------------------------------------------

    @Bean
    ElasticsearchIndexAdmin elasticsearchIndexAdmin(ElasticsearchClient client, SearchProperties properties) {
        return new ElasticsearchIndexAdmin(client, properties.index().readAlias());
    }

    @Bean
    ElasticsearchReportIndex elasticsearchReportIndex(ElasticsearchClient client, SearchProperties properties) {
        return new ElasticsearchReportIndex(client, properties.index().readAlias(), properties.index().refreshOnWrite());
    }

    @Bean
    ProjectionLedger projectionLedger(JdbcTemplate jdbc) {
        return new JdbcProjectionLedger(jdbc);
    }

    @Bean
    DeadLetterStore deadLetterStore(JdbcTemplate jdbc) {
        return new JdbcDeadLetterStore(jdbc);
    }

    @Bean
    PendingIndexOperations pendingIndexOperations(JdbcTemplate jdbc, ObjectMapper objectMapper,
                                                  PlatformTransactionManager transactions) {
        return new JdbcPendingIndexOperations(jdbc, objectMapper, transactions);
    }

    @Bean
    GenerationRegistry generationRegistry(JdbcTemplate jdbc, PlatformTransactionManager transactions) {
        return new JdbcGenerationRegistry(jdbc, transactions);
    }

    @Bean
    UnitOfWork unitOfWork(PlatformTransactionManager transactionManager) {
        return new TransactionalUnitOfWork(new TransactionTemplate(transactionManager));
    }

    @Bean
    KafkaReportEventLog reportEventLog(ConsumerFactory<String, String> consumerFactory,
                                       ReportEventTranslator translator, SearchProperties properties) {
        return new KafkaReportEventLog(consumerFactory, translator, properties.events().topic());
    }

    // ---- Application services ----------------------------------------------------------

    @Bean
    IndexSynchronizer indexSynchronizer(PendingIndexOperations operations, ElasticsearchReportIndex index,
                                        DeadLetterStore deadLetters) {
        return new IndexSynchronizer(operations, index, deadLetters);
    }

    @Bean
    ReportProjectionService reportProjectionService(ProjectionLedger ledger, PendingIndexOperations operations,
                                                    GenerationRegistry generations, IndexSynchronizer synchronizer,
                                                    DeadLetterStore deadLetters, UnitOfWork unitOfWork) {
        return new ReportProjectionService(ledger, operations, generations, synchronizer, deadLetters, unitOfWork);
    }

    @Bean
    IndexGenerationService indexGenerationService(GenerationRegistry generations, ElasticsearchIndexAdmin admin,
                                                  KafkaReportEventLog eventLog, ReportProjectionService projector,
                                                  Clock clock, PendingIndexOperations operations, IndexSynchronizer synchronizer) {
        return new IndexGenerationService(generations, admin, eventLog, projector, clock, operations, synchronizer);
    }

    @Bean
    ReportSearchService reportSearchService(ElasticsearchReportIndex index, Clock clock) {
        return new ReportSearchService(index, clock);
    }

    // ---- Inbound Kafka adapter ---------------------------------------------------------

    @Bean
    ReportEventTranslator reportEventTranslator(ObjectMapper objectMapper) {
        return new ReportEventTranslator(objectMapper);
    }

    @Bean
    ConsumerProgress consumerProgress(Clock clock) {
        return new ConsumerProgress(clock);
    }

    @Bean
    ConsumerMetrics consumerMetrics(MeterRegistry registry, ConsumerProgress progress) {
        return new ConsumerMetrics(registry, progress);
    }

    @Bean
    ConsumerHealthIndicator searchConsumerHealthIndicator(KafkaListenerEndpointRegistry registry,
                                                          ConsumerProgress progress, SearchProperties properties) {
        boolean enabled = properties.mode() == SearchProperties.Mode.LIVE && properties.consumer().enabled();
        return new ConsumerHealthIndicator(registry, progress, enabled, properties.consumer().failureThreshold());
    }

    // ---- Startup -----------------------------------------------------------------------

    @Bean
    @Order(0)
    @ConditionalOnProperty(name = "huellamap.search.index.bootstrap", havingValue = "true", matchIfMissing = true)
    ApplicationRunner searchIndexBootstrap(IndexGenerationService generations, SearchProperties properties) {
        return arguments -> generations.bootstrap(new ProjectionTarget(properties.index().initialIndex()));
    }

    /** Live mode: consumer, error handling, recovery and maintenance jobs. */
    @Configuration
    @EnableScheduling
    @ConditionalOnProperty(name = "huellamap.search.mode", havingValue = "live", matchIfMissing = true)
    static class LiveMode {

        @Bean
        ConsumerRecovery consumerRecovery(KafkaListenerEndpointRegistry registry, TaskScheduler scheduler,
                                          ConsumerProgress progress, SearchProperties properties, Clock clock) {
            return new ConsumerRecovery(registry, scheduler, progress, properties.retry().recoveryPause(), clock);
        }

        @Bean
        DeadLetterRecoverer deadLetterRecoverer(ReportProjectionService projector, ObjectMapper objectMapper,
                                                ConsumerRecovery recovery, ConsumerMetrics metrics) {
            return new DeadLetterRecoverer(projector, objectMapper, recovery, metrics);
        }

        /**
         * Permanent failures (invalid events) skip retries and are quarantined before the offset is
         * committed. Transient failures get bounded exponential retries, then {@link ConsumerRecovery}
         * pauses the consumer without committing and a new cycle starts after the pause.
         */
        @Bean
        DefaultErrorHandler reportEventErrorHandler(DeadLetterRecoverer recoverer, ConsumerProgress progress,
                                                    ConsumerMetrics metrics, SearchProperties properties) {
            SearchProperties.Retry retry = properties.retry();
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
                SearchProperties properties) {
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
        IndexSynchronizationJob indexSynchronizationJob(IndexSynchronizer synchronizer,
                                                        PendingIndexOperations operations, MeterRegistry registry) {
            return new IndexSynchronizationJob(synchronizer, operations, registry);
        }

        @Bean
        RetentionJob retentionJob(JdbcTemplate jdbc, SearchProperties properties) {
            SearchProperties.Retention retention = properties.retention();
            return new RetentionJob(jdbc, retention.inbox(), retention.resolvedQuarantine(), retention.openQuarantine());
        }
    }

    @Configuration
    @ConditionalOnProperty(name = "huellamap.search.mode", havingValue = "rebuild")
    static class RebuildMode {
        @Bean
        IndexRebuildRunner indexRebuildRunner(IndexGenerationService generations, SearchProperties properties, IndexSynchronizer synchronizer) {
            SearchProperties.Rebuild rebuild = properties.rebuild();
            if (rebuild.targetIndex() == null || rebuild.targetIndex().isBlank()) {
                throw new IllegalStateException("Rebuild mode requires huellamap.search.rebuild.target-index.");
            }
            return new IndexRebuildRunner(generations, new IndexRebuildRunner.Settings(rebuild.targetIndex(),
                    rebuild.action(), rebuild.autoPromote(), rebuild.maxDuration(), rebuild.reportId(), rebuild.version()), synchronizer);
        }

        @Bean
        @Order(1)
        ApplicationRunner indexRebuildJob(IndexRebuildRunner runner, ApplicationContext context) {
            return arguments -> {
                runner.run();
                System.exit(SpringApplication.exit(context, () -> 0));
            };
        }
    }
}
