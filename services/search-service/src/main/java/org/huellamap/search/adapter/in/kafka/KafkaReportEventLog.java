package org.huellamap.search.adapter.in.kafka;

import org.apache.kafka.clients.consumer.Consumer;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.OffsetAndMetadata;
import org.apache.kafka.common.PartitionInfo;
import org.apache.kafka.common.TopicPartition;
import org.huellamap.search.application.InvalidReportEventException;
import org.huellamap.search.application.SourcePosition;
import org.huellamap.search.application.SourcePosition.SourcePartition;
import org.huellamap.search.application.port.out.ReportEventLog;
import org.springframework.kafka.core.ConsumerFactory;

import java.time.Duration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;

/**
 * Replay side of the Kafka adapter. A session assigns every partition of the topic explicitly
 * (no group rebalancing during a rebuild), resumes from the reader's committed offsets or the
 * beginning, and commits only when told to after the events were handled.
 */
public class KafkaReportEventLog implements ReportEventLog {
    private static final Duration POLL = Duration.ofSeconds(1);
    private static final Duration METADATA = Duration.ofSeconds(30);

    private final ConsumerFactory<String, String> consumerFactory;
    private final ReportEventTranslator translator;
    private final String topic;

    public KafkaReportEventLog(ConsumerFactory<String, String> consumerFactory, ReportEventTranslator translator,
                               String topic) {
        this.consumerFactory = consumerFactory;
        this.translator = translator;
        this.topic = topic;
    }

    @Override
    public Map<SourcePartition, Long> endOffsets() {
        try (Consumer<String, String> consumer = consumerFactory.createConsumer(null, "search-log-end", null, settings())) {
            Map<SourcePartition, Long> ends = new HashMap<>();
            consumer.endOffsets(partitions(consumer), METADATA)
                    .forEach((partition, offset) -> ends.put(toSource(partition), offset));
            return ends;
        }
    }

    @Override
    public ReplaySession open(String readerName) {
        Consumer<String, String> consumer = consumerFactory.createConsumer(readerName, "replay", null, settings());
        try {
            List<TopicPartition> partitions = partitions(consumer);
            consumer.assign(partitions);
            Map<TopicPartition, OffsetAndMetadata> committed = consumer.committed(new java.util.HashSet<>(partitions), METADATA);
            Map<TopicPartition, Long> beginnings = consumer.beginningOffsets(partitions, METADATA);
            for (TopicPartition partition : partitions) {
                OffsetAndMetadata offset = committed.get(partition);
                long next = offset == null ? 0 : offset.offset();
                if (next < beginnings.get(partition)) {
                    throw new IllegalStateException("Replay history is unavailable for " + partition
                            + "; use a complete source snapshot before rebuilding.");
                }
                consumer.seek(partition, next);
            }
            return new KafkaSession(consumer, partitions);
        } catch (RuntimeException failure) {
            consumer.close();
            throw failure;
        }
    }

    private List<TopicPartition> partitions(Consumer<String, String> consumer) {
        List<PartitionInfo> infos = consumer.partitionsFor(topic, METADATA);
        if (infos == null || infos.isEmpty()) {
            throw new IllegalStateException("Topic " + topic + " has no partitions.");
        }
        return infos.stream().map(info -> new TopicPartition(info.topic(), info.partition())).toList();
    }

    private static Properties settings() {
        Properties properties = new Properties();
        properties.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");
        properties.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "none");
        return properties;
    }

    private static SourcePartition toSource(TopicPartition partition) {
        return new SourcePartition(partition.topic(), partition.partition());
    }

    private final class KafkaSession implements ReplaySession {
        private final Consumer<String, String> consumer;
        private final List<TopicPartition> partitions;

        private KafkaSession(Consumer<String, String> consumer, List<TopicPartition> partitions) {
            this.consumer = consumer;
            this.partitions = partitions;
        }

        @Override
        public List<Delivery> poll() {
            List<Delivery> deliveries = new ArrayList<>();
            for (ConsumerRecord<String, String> record : consumer.poll(POLL)) {
                SourcePosition position = new SourcePosition(record.topic(), record.partition(), record.offset());
                String value = record.value();
                Integer bytes = DeadLetterRecoverer.payloadBytes(value);
                String hash = DeadLetterRecoverer.hash(value);
                try {
                    deliveries.add(new Delivery(position, translator.translate(record.key(), value), null,
                            bytes == null ? 0 : bytes, hash));
                } catch (InvalidReportEventException invalid) {
                    deliveries.add(new Delivery(position, null, invalid, bytes == null ? 0 : bytes, hash));
                }
            }
            return deliveries;
        }

        @Override
        public void commit() {
            Map<TopicPartition, OffsetAndMetadata> offsets = new HashMap<>();
            for (TopicPartition partition : partitions) {
                offsets.put(partition, new OffsetAndMetadata(consumer.position(partition, METADATA)));
            }
            consumer.commitSync(offsets, METADATA);
        }

        @Override
        public Map<SourcePartition, Long> positions() {
            Map<SourcePartition, Long> positions = new HashMap<>();
            for (TopicPartition partition : partitions) {
                positions.put(toSource(partition), consumer.position(partition, METADATA));
            }
            return positions;
        }

        @Override
        public void close() {
            consumer.close();
        }
    }
}
