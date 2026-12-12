package org.huellamap.analytics.adapter.in.kafka;

import org.apache.kafka.clients.admin.Admin;
import org.apache.kafka.clients.admin.DescribeTopicsOptions;
import org.apache.kafka.clients.admin.ListOffsetsOptions;
import org.apache.kafka.clients.admin.OffsetSpec;
import org.apache.kafka.common.TopicPartition;
import org.huellamap.analytics.domain.indicator.Indicators.PartitionCoverage;

import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.stream.Collectors;

public class KafkaHistoryBoundary {
    private final Admin admin;
    private final String topic;

    public KafkaHistoryBoundary(Admin admin, String topic) {
        this.admin = admin;
        this.topic = topic;
    }

    public boolean verified(List<PartitionCoverage> coverage) {
        if (coverage.isEmpty() || coverage.stream().anyMatch(row -> !row.topic().equals(topic) || !row.fromBeginning())) {
            return false;
        }
        try {
            var description = admin.describeTopics(List.of(topic), new DescribeTopicsOptions().timeoutMs(1000))
                    .topicNameValues().get(topic).get(1, TimeUnit.SECONDS);
            var request = description.partitions().stream().collect(Collectors.toMap(
                    partition -> new TopicPartition(topic, partition.partition()), partition -> OffsetSpec.latest()));
            var ends = admin.listOffsets(request, new ListOffsetsOptions().timeoutMs(1000))
                    .all().get(1, TimeUnit.SECONDS);
            return matchesBoundary(coverage, ends.entrySet().stream().collect(Collectors.toMap(
                    entry -> entry.getKey().partition(), entry -> entry.getValue().offset())));
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            return false;
        } catch (ExecutionException | TimeoutException exception) {
            return false;
        }
    }

    static boolean matchesBoundary(List<PartitionCoverage> coverage, Map<Integer, Long> ends) {
        var observed = coverage.stream().collect(Collectors.toMap(PartitionCoverage::partition,
                PartitionCoverage::lastOffset));
        return !ends.isEmpty() && ends.keySet().containsAll(observed.keySet())
                && ends.entrySet().stream().allMatch(entry ->
                        observed.getOrDefault(entry.getKey(), -1L) == entry.getValue() - 1);
    }
}
