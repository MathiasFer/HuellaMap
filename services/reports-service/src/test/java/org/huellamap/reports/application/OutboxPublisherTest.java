package org.huellamap.reports.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.kafka.core.KafkaTemplate;

import java.time.Instant;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertArrayEquals;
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
        var row = closed(mapper, 2);
        var eventId = row.id();
        var reportId = row.aggregateId();
        when(repository.claimOutboxRecord()).thenReturn(Optional.of(row));
        when(kafka.send(eq("reports.events"), eq(reportId.toString()), anyString()))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("synthetic retry")))
                .thenReturn(CompletableFuture.completedFuture(null));

        var publisher = new OutboxPublisher(repository, kafka, mapper, "reports.events", 3);
        publisher.publishOne();
        publisher.publishOne();

        var messages = ArgumentCaptor.forClass(String.class);
        verify(kafka, times(2)).send(eq("reports.events"), eq(reportId.toString()), messages.capture());
        assertEquals(messages.getAllValues().getFirst(), messages.getAllValues().getLast());
        var envelope = mapper.readTree(messages.getValue());
        assertEquals(eventId.toString(), envelope.path("eventId").asText());
        assertEquals("2026-12-01T10:15:00Z", envelope.path("occurredAt").asText());
        verify(repository).markOutboxFailure(row, "ExecutionException", false);
        verify(repository).markOutboxPublished(row);
    }

    @Test
    void sendsEverythingPendingInOneRunAndStopsAtAFailure() throws Exception {
        var repository = mock(ReportRepository.class);
        @SuppressWarnings("unchecked")
        KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
        var row = closed(new ObjectMapper(), 1);
        when(kafka.send(anyString(), anyString(), anyString())).thenReturn(CompletableFuture.completedFuture(null));
        var publisher = new OutboxPublisher(repository, kafka, new ObjectMapper().registerModule(new JavaTimeModule()), "reports.events", 3);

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

    @Test
    void quarantinesInvalidContractWithoutBlockingNextEvent() throws Exception {
        var repository = mock(ReportRepository.class);
        @SuppressWarnings("unchecked")
        KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
        var mapper = new ObjectMapper().registerModule(new JavaTimeModule());
        var valid = closed(mapper, 2);
        var invalid = new ReportRepository.OutboxRecord(UUID.randomUUID(), valid.aggregateId(), "ReportClosed",
                "{\"schemaVersion\":99}", valid.queuedAt(), 1);
        when(repository.claimOutboxRecord()).thenReturn(Optional.of(invalid), Optional.of(valid), Optional.empty());
        when(kafka.send(anyString(), anyString(), anyString())).thenReturn(CompletableFuture.completedFuture(null));

        new OutboxPublisher(repository, kafka, mapper, "reports.events", 3).publishPending();

        verify(repository).markOutboxFailure(invalid, "INVALID_EVENT_CONTRACT", true);
        verify(repository).markOutboxPublished(valid);
        verify(kafka).send(anyString(), anyString(), anyString());
    }

    @Test
    void parksTransportFailureAtAttemptLimit() throws Exception {
        var repository = mock(ReportRepository.class);
        @SuppressWarnings("unchecked")
        KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
        var mapper = new ObjectMapper().registerModule(new JavaTimeModule());
        var valid = closed(mapper, 2);
        when(repository.claimOutboxRecord()).thenReturn(Optional.of(valid), Optional.empty());
        when(kafka.send(anyString(), anyString(), anyString()))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("synthetic failure")));

        new OutboxPublisher(repository, kafka, mapper, "reports.events", 1).publishPending();

        verify(repository).markOutboxFailure(valid, "ExecutionException", true);
        verify(repository, times(2)).claimOutboxRecord();
    }

    @Test
    void leavesClaimInPlaceWhenAcknowledgementMayStillArrive() throws Exception {
        var repository = mock(ReportRepository.class);
        @SuppressWarnings("unchecked")
        KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
        var mapper = new ObjectMapper().registerModule(new JavaTimeModule());
        var row = closed(mapper, 2);
        when(repository.claimOutboxRecord()).thenReturn(Optional.of(row));
        var uncertain = new CompletableFuture<org.springframework.kafka.support.SendResult<String, String>>() {
            @Override
            public org.springframework.kafka.support.SendResult<String, String> get(
                    long time, java.util.concurrent.TimeUnit unit) throws java.util.concurrent.TimeoutException {
                throw new java.util.concurrent.TimeoutException();
            }
        };
        when(kafka.send(anyString(), anyString(), anyString())).thenReturn(uncertain);

        new OutboxPublisher(repository, kafka, mapper, "reports.events", 1).publishPending();

        verify(repository).claimOutboxRecord();
        org.mockito.Mockito.verifyNoMoreInteractions(repository);
    }

    @Test
    void packagedSchemasMatchCanonicalContracts() throws Exception {
        for (int version : new int[]{1, 2}) {
            try (var schema = OutboxPublisher.class.getResourceAsStream("/schemas/reports-v" + version + ".json")) {
                assertArrayEquals(Files.readAllBytes(contract(version, "schema.json")), schema.readAllBytes());
            }
        }
    }

    private static ReportRepository.OutboxRecord closed(ObjectMapper mapper, int version) throws Exception {
        var event = mapper.readTree(contract(version, "closed.json").toFile());
        return new ReportRepository.OutboxRecord(UUID.fromString(event.get("eventId").asText()),
                UUID.fromString(event.get("aggregateId").asText()), event.get("eventType").asText(),
                event.get("payload").toString(), Instant.parse("2026-12-01T10:15:01Z"), 1);
    }

    private static Path contract(int version, String file) {
        return Path.of("..", "..", "contracts", "events", "reports", "v" + version, file);
    }
}
