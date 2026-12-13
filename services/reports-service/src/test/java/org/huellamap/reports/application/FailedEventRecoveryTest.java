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

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class FailedEventRecoveryTest {
    private static final Instant NOW = Instant.parse("2026-12-12T10:00:00Z");
    private final ObjectMapper objectMapper = new ObjectMapper().registerModule(new JavaTimeModule());
    private final ReportRepository repository = mock(ReportRepository.class);
    private final N8nWebhookClient webhook = mock(N8nWebhookClient.class);
    private final FailedEventRecovery recovery = new FailedEventRecovery(objectMapper, repository, webhook,
            new N8nRetryPolicy(5, 1_000, 8_000, Clock.fixed(NOW, ZoneOffset.UTC)), 20);

    @Test
    void forwardsAndResolvesTheStoredEvent() throws Exception {
        ReportEventEnvelope event = event();

        recovery.recover(record(event, 2, 0));

        verify(webhook).forward(event);
        verify(repository).markEventProcessed(event.eventId());
    }

    @Test
    void retriesTransientFailuresWithIncreasingDelays() throws Exception {
        ReportEventEnvelope event = event();
        doThrow(new N8nDeliveryException(Kind.TRANSIENT, 500, "HTTP 500")).when(webhook).forward(event);
        ReportRepository.FailedEventRecord second = record(event, 1, 0);
        ReportRepository.FailedEventRecord third = record(event, 2, 0);
        ReportRepository.FailedEventRecord fourth = record(event, 3, 0);

        recovery.recover(second);
        recovery.recover(third);
        recovery.recover(fourth);

        verify(repository).recordRetryFailure(second.id(), "HTTP 500", FailureKind.TRANSIENT, 2, 0, NOW.plusMillis(2_000));
        verify(repository).recordRetryFailure(third.id(), "HTTP 500", FailureKind.TRANSIENT, 3, 0, NOW.plusMillis(4_000));
        verify(repository).recordRetryFailure(fourth.id(), "HTTP 500", FailureKind.TRANSIENT, 4, 0, NOW.plusMillis(8_000));
        verify(repository, never()).markEventProcessed(any());
    }

    @Test
    void deadLettersTheFifthFailedAttempt() throws Exception {
        ReportEventEnvelope event = event();
        doThrow(new N8nDeliveryException(Kind.TRANSIENT, 503, "HTTP 503")).when(webhook).forward(event);
        ReportRepository.FailedEventRecord last = record(event, 4, 0);

        recovery.recover(last);

        verify(repository).recordRetryFailure(eq(last.id()), eq("HTTP 503"), eq(FailureKind.TRANSIENT),
                eq(5), eq(0), isNull());
    }

    @Test
    void keepsRetryingAnUnavailableN8nWithoutConsumingAttempts() throws Exception {
        ReportEventEnvelope event = event();
        doThrow(new N8nDeliveryException(Kind.UNAVAILABLE, null, "unreachable")).when(webhook).forward(event);
        ReportRepository.FailedEventRecord pending = record(event, 4, 30);

        recovery.recover(pending);

        verify(repository).recordRetryFailure(pending.id(), "unreachable", FailureKind.UNAVAILABLE, 4, 31,
                NOW.plusMillis(8_000));
    }

    @Test
    void resolvesWithoutForwardingAlreadyProcessedEvents() throws Exception {
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(true);

        recovery.recover(record(event, 1, 0));

        verify(webhook, never()).forward(any());
        verify(repository).markFailedEventResolved(any());
    }

    @Test
    void deadLettersAStoredPayloadThatCannotBeParsed() {
        UUID id = UUID.randomUUID();

        recovery.recover(new ReportRepository.FailedEventRecord(id, UUID.randomUUID(), "{broken", 0, 0));

        verify(webhook, never()).forward(any());
        verify(repository).recordRetryFailure(eq(id), any(), eq(FailureKind.MALFORMED), anyInt(), anyInt(), isNull());
    }

    @Test
    void drainsABatchOfDueEventsPerTick() throws Exception {
        ReportEventEnvelope first = event();
        ReportEventEnvelope second = event();
        when(repository.claimFailedEvents(20)).thenReturn(List.of(record(first, 1, 0), record(second, 0, 3)));

        recovery.recoverDue();

        verify(webhook).forward(first);
        verify(webhook).forward(second);
        verify(repository).markEventProcessed(first.eventId());
        verify(repository).markEventProcessed(second.eventId());
    }

    private ReportRepository.FailedEventRecord record(ReportEventEnvelope event, int attempts, int unavailable)
            throws Exception {
        return new ReportRepository.FailedEventRecord(
                UUID.randomUUID(), event.eventId(), objectMapper.writeValueAsString(event), attempts, unavailable);
    }

    private static ReportEventEnvelope event() {
        return new ReportEventEnvelope(UUID.randomUUID(), UUID.randomUUID(), "ReportCreated",
                Instant.now(), new ObjectMapper().createObjectNode());
    }
}
