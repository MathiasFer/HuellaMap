package org.huellamap.reports.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import org.huellamap.reports.infrastructure.N8nWebhookClient;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.UUID;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class FailedEventRecoveryTest {
    private final ObjectMapper objectMapper = new ObjectMapper().registerModule(new JavaTimeModule());
    private final ReportRepository repository = mock(ReportRepository.class);
    private final N8nWebhookClient webhook = mock(N8nWebhookClient.class);
    private final FailedEventRecovery recovery = new FailedEventRecovery(
            objectMapper, repository, webhook, 1_000, 8_000);

    @Test
    void forwardsAndResolvesTheStoredEvent() throws Exception {
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(false);

        recovery.recover(record(event, 2));

        verify(webhook).forward(event);
        verify(repository).markEventProcessed(event.eventId());
        verify(repository).markFailedEventResolved(any());
    }

    @Test
    void reschedulesWithCappedBackoffWhenTheWebhookIsStillUnavailable() throws Exception {
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(false);
        doThrow(new IllegalStateException("n8n unavailable")).when(webhook).forward(event);

        recovery.recover(record(event, 20));

        verify(repository, never()).markFailedEventResolved(any());
        verify(repository).rescheduleFailedEvent(any(), eq("n8n unavailable"), any(Instant.class));
    }

    @Test
    void resolvesWithoutForwardingAlreadyProcessedEvents() throws Exception {
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(true);

        recovery.recover(record(event, 1));

        verify(webhook, never()).forward(any());
        verify(repository).markFailedEventResolved(any());
    }

    private ReportRepository.FailedEventRecord record(ReportEventEnvelope event, int attempts) throws Exception {
        return new ReportRepository.FailedEventRecord(
                UUID.randomUUID(), event.eventId(), objectMapper.writeValueAsString(event), attempts);
    }

    private static ReportEventEnvelope event() {
        return new ReportEventEnvelope(UUID.randomUUID(), UUID.randomUUID(), "ReportCreated",
                Instant.now(), new ObjectMapper().createObjectNode());
    }
}
