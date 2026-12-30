package org.huellamap.reports.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.kafka.core.KafkaTemplate;

import java.time.Instant;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class OutboxPublisherTest {
    @Test
    void retriesWithTheSameEventIdAggregateKeyAndBusinessTime() throws Exception {
        var repository = mock(ReportRepository.class);
        @SuppressWarnings("unchecked")
        KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
        var mapper = new ObjectMapper().registerModule(new JavaTimeModule());
        var eventId = UUID.randomUUID();
        var reportId = UUID.randomUUID();
        var row = new ReportRepository.OutboxRecord(eventId, reportId, "ReportClosed",
                "{\"schemaVersion\":2,\"closedAt\":\"2026-12-01T10:15:00Z\"}",
                Instant.parse("2026-12-01T10:15:01Z"));
        when(repository.claimOutboxRecord()).thenReturn(Optional.of(row));
        when(kafka.send(eq("reports.events"), eq(reportId.toString()), anyString()))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("synthetic retry")))
                .thenReturn(CompletableFuture.completedFuture(null));

        var publisher = new OutboxPublisher(repository, kafka, mapper, "reports.events");
        publisher.publishOne();
        publisher.publishOne();

        var messages = ArgumentCaptor.forClass(String.class);
        verify(kafka, times(2)).send(eq("reports.events"), eq(reportId.toString()), messages.capture());
        assertEquals(messages.getAllValues().getFirst(), messages.getAllValues().getLast());
        var envelope = mapper.readTree(messages.getValue());
        assertEquals(eventId.toString(), envelope.path("eventId").asText());
        assertEquals("2026-12-01T10:15:00Z", envelope.path("occurredAt").asText());
        verify(repository).markOutboxFailure(eventId, "ExecutionException");
        verify(repository).markOutboxPublished(eventId);
    }

    @Test
    void sendsEverythingPendingInOneRunAndStopsAtAFailure() {
        var repository = mock(ReportRepository.class);
        @SuppressWarnings("unchecked")
        KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
        var row = new ReportRepository.OutboxRecord(UUID.randomUUID(), UUID.randomUUID(), "ReportCreated",
                "{\"schemaVersion\":1}", Instant.parse("2026-12-01T10:15:01Z"));
        when(kafka.send(anyString(), anyString(), anyString())).thenReturn(CompletableFuture.completedFuture(null));
        var publisher = new OutboxPublisher(repository, kafka, new ObjectMapper().registerModule(new JavaTimeModule()), "reports.events");

        when(repository.claimOutboxRecord()).thenReturn(Optional.of(row), Optional.of(row), Optional.of(row), Optional.empty());
        publisher.publishPending();
        verify(kafka, times(3)).send(anyString(), anyString(), anyString());

        when(repository.claimOutboxRecord()).thenReturn(Optional.of(row));
        publisher.publishPending();
        verify(kafka, times(3 + OutboxPublisher.MAXIMUM_PER_RUN)).send(anyString(), anyString(), anyString());

        when(kafka.send(anyString(), anyString(), anyString()))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("synthetic failure")));
        publisher.publishPending();
        verify(kafka, times(4 + OutboxPublisher.MAXIMUM_PER_RUN)).send(anyString(), anyString(), anyString());
    }
}
