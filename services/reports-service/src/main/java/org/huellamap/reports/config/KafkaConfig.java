package org.huellamap.reports.config;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.config.ConcurrentKafkaListenerContainerFactory;
import org.springframework.kafka.core.ConsumerFactory;
import org.springframework.kafka.core.KafkaAdmin;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.listener.ContainerProperties;
import org.springframework.kafka.listener.DefaultErrorHandler;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.util.backoff.FixedBackOff;

@Configuration
public class KafkaConfig {
    @Bean
    DefaultErrorHandler kafkaErrorHandler() {
        return new DefaultErrorHandler(
                (record, exception) -> {
                    throw new IllegalStateException("Kafka event delivery remains pending and will be retried.", exception);
                },
                new FixedBackOff(5_000L, FixedBackOff.UNLIMITED_ATTEMPTS));
    }

    @Bean
    ConcurrentKafkaListenerContainerFactory<String, String> kafkaListenerContainerFactory(
            ConsumerFactory<String, String> consumerFactory,
            DefaultErrorHandler kafkaErrorHandler) {
        ConcurrentKafkaListenerContainerFactory<String, String> factory = new ConcurrentKafkaListenerContainerFactory<>();
        factory.setConsumerFactory(consumerFactory);
        factory.setCommonErrorHandler(kafkaErrorHandler);
        factory.getContainerProperties().setAckMode(ContainerProperties.AckMode.RECORD);
        return factory;
    }

    @Bean
    @ConditionalOnProperty(name = "huellamap.events.enabled", havingValue = "true", matchIfMissing = true)
    KafkaAdmin.NewTopics reportTopics(
            @Value("${huellamap.events.topic}") String topic,
            @Value("${huellamap.events.retention-ms}") long retentionMs,
            @Value("${huellamap.events.retention-bytes}") long retentionBytes) {
        return new KafkaAdmin.NewTopics(TopicBuilder.name(topic)
                .partitions(1)
                .replicas(1)
                .config("retention.ms", Long.toString(retentionMs))
                .config("retention.bytes", Long.toString(retentionBytes))
                .build());
    }
}
