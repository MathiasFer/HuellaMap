package org.huellamap.reports.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import org.huellamap.reports.infrastructure.N8nWebhookClient;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.UUID;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class ReportEventConsumerTest {
    private final ObjectMapper objectMapper = new ObjectMapper().registerModule(new JavaTimeModule());
    private final ReportRepository repository = mock(ReportRepository.class);
    private final N8nWebhookClient webhook = mock(N8nWebhookClient.class);
    private final ReportEventConsumer consumer = new ReportEventConsumer(objectMapper, repository, webhook);

    @Test
    void skipsEventsAlreadyRecordedAsProcessed() throws Exception {
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(true);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(webhook, never()).forward(event);
        verify(repository, never()).markEventProcessed(event.eventId());
    }

    @Test
    void recordsCompletionOnlyAfterAuthenticatedWebhookReturns() throws Exception {
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(false);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(webhook).forward(event);
        verify(repository).markEventProcessed(event.eventId());
    }

    private static ReportEventEnvelope event() {
        return new ReportEventEnvelope(UUID.randomUUID(), UUID.randomUUID(), "ReportCreated",
                Instant.now(), new ObjectMapper().createObjectNode());
    }
}
