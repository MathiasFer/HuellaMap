package org.huellamap.reports.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import org.huellamap.reports.infrastructure.N8nDeliveryException;
import org.huellamap.reports.infrastructure.N8nDeliveryException.Kind;
import org.huellamap.reports.infrastructure.N8nWebhookClient;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.huellamap.reports.infrastructure.ReportRepository.FailureKind;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class ReportEventConsumerTest {
    private static final Instant NOW = Instant.parse("2026-12-12T10:00:00Z");
    private final ObjectMapper objectMapper = new ObjectMapper().registerModule(new JavaTimeModule());
    private final ReportRepository repository = mock(ReportRepository.class);
    private final N8nWebhookClient webhook = mock(N8nWebhookClient.class);
    private final ReportEventConsumer consumer = new ReportEventConsumer(objectMapper, repository, webhook,
            new N8nRetryPolicy(5, 1_000, 8_000, Clock.fixed(NOW, ZoneOffset.UTC)));

    @Test
    void skipsEventsAlreadyRecordedAsProcessed() throws Exception {
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(true);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(webhook, never()).forward(any());
        verify(repository, never()).markEventProcessed(event.eventId());
        verify(repository).resolveFailedEvent(event.eventId());
    }

    @Test
    void recordsCompletionOnlyAfterTheWebhookConfirmsAcceptance() throws Exception {
        ReportEventEnvelope event = event();

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(webhook).forward(event);
        verify(repository).markEventProcessed(event.eventId());
        verify(repository, never()).recordFailedEvent(any(), any(), anyString(), anyString(), any(), anyInt(), any());
    }

    @Test
    void schedulesATransientFailureAfterOneInlineAttemptWithoutBlockingThePartition() throws Exception {
        ReportEventEnvelope event = event();
        doThrow(new N8nDeliveryException(Kind.TRANSIENT, 503, "HTTP 503")).when(webhook).forward(event);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(repository, never()).markEventProcessed(event.eventId());
        ArgumentCaptor<String> payload = ArgumentCaptor.forClass(String.class);
        verify(repository).recordFailedEvent(eq(event.eventId()), eq("ReportCreated"), payload.capture(),
                eq("HTTP 503"), eq(FailureKind.TRANSIENT), eq(1), eq(NOW.plusMillis(1_000)));
        assertEquals(objectMapper.readTree(objectMapper.writeValueAsString(event)),
                objectMapper.readTree(payload.getValue()));
    }

    @Test
    void anUnreachableN8nDoesNotConsumeTheAttemptBudget() throws Exception {
        ReportEventEnvelope event = event();
        doThrow(new N8nDeliveryException(Kind.UNAVAILABLE, null, "unreachable")).when(webhook).forward(event);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(repository).recordFailedEvent(eq(event.eventId()), eq("ReportCreated"), anyString(),
                eq("unreachable"), eq(FailureKind.UNAVAILABLE), eq(0), eq(NOW.plusMillis(1_000)));
    }

    @Test
    void deadLettersAPermanentRejectionImmediately() throws Exception {
        ReportEventEnvelope event = event();
        doThrow(new N8nDeliveryException(Kind.PERMANENT, 422, "HTTP 422")).when(webhook).forward(event);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(repository).recordFailedEvent(eq(event.eventId()), eq("ReportCreated"), anyString(),
                eq("HTTP 422"), eq(FailureKind.PERMANENT), eq(1), isNull());
    }

    @Test
    void leavesARedeliveredEventToTheRecoveryThatAlreadyOwnsIt() throws Exception {
        ReportEventEnvelope event = event();
        when(repository.hasOpenFailedEvent(event.eventId())).thenReturn(true);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(webhook, never()).forward(any());
        verify(repository, never()).recordFailedEvent(any(), any(), anyString(), anyString(), any(), anyInt(), any());
    }

    @Test
    void deadLettersAnUnparseableMessageWithoutARetrySchedule() {
        String malformed = "{not-json}";

        consumer.consume(malformed);

        verify(webhook, never()).forward(any());
        verify(repository).recordFailedEvent(isNull(), isNull(), eq(malformed), anyString(),
                eq(FailureKind.MALFORMED), eq(0), isNull());
    }

    @Test
    void deadLettersAnEventWithoutIdentity() {
        String anonymous = "{\"eventType\":\"ReportCreated\",\"payload\":{}}";

        consumer.consume(anonymous);

        verify(webhook, never()).forward(any());
        verify(repository).recordFailedEvent(isNull(), eq("ReportCreated"), eq(anonymous), anyString(),
                eq(FailureKind.MALFORMED), eq(0), isNull());
    }

    private static ReportEventEnvelope event() {
        return new ReportEventEnvelope(UUID.randomUUID(), UUID.randomUUID(), "ReportCreated",
                Instant.now(), new ObjectMapper().createObjectNode());
    }
}
