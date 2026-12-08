package org.huellamap.reports.application;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import org.huellamap.reports.infrastructure.N8nWebhookClient;
import org.huellamap.reports.infrastructure.ReportEventEnvelope;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.time.Instant;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class ReportEventConsumerTest {
    private final ObjectMapper objectMapper = new ObjectMapper().registerModule(new JavaTimeModule());
    private final ReportRepository repository = mock(ReportRepository.class);
    private final N8nWebhookClient webhook = mock(N8nWebhookClient.class);

    @Test
    void skipsEventsAlreadyRecordedAsProcessed() throws Exception {
        ReportEventConsumer consumer = consumer(3, 0);
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(true);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(webhook, never()).forward(event);
        verify(repository, never()).markEventProcessed(event.eventId());
        verify(repository).resolveFailedEvent(event.eventId());
    }

    @Test
    void recordsCompletionOnlyAfterAuthenticatedWebhookReturns() throws Exception {
        ReportEventConsumer consumer = consumer(3, 0);
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(false);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(webhook).forward(event);
        verify(repository).markEventProcessed(event.eventId());
        verify(repository, never()).recordFailedEvent(any(), any(), anyString(), anyString(), any());
    }

    @Test
    void retriesBoundedWebhookFailuresBeforeStoringTheDurableFailedEvent() throws Exception {
        ReportEventConsumer consumer = consumer(3, 0);
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(false);
        doThrow(new IllegalStateException("n8n unavailable")).when(webhook).forward(event);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(webhook, times(3)).forward(event);
        verify(repository, never()).markEventProcessed(event.eventId());
        ArgumentCaptor<String> payload = ArgumentCaptor.forClass(String.class);
        verify(repository).recordFailedEvent(eq(event.eventId()), eq("ReportCreated"),
                payload.capture(), eq("n8n unavailable"), any());

        assertEqualsJsonEvent(objectMapper.writeValueAsString(event), payload.getValue());
    }

    @Test
    void stopsRetryingAsSoonAsTheWebhookSucceeds() throws Exception {
        ReportEventConsumer consumer = consumer(3, 0);
        ReportEventEnvelope event = event();
        when(repository.hasProcessedEvent(event.eventId())).thenReturn(false);
        doThrow(new IllegalStateException("temporary outage")).doNothing().when(webhook).forward(event);

        consumer.consume(objectMapper.writeValueAsString(event));

        verify(webhook, times(2)).forward(event);
        verify(repository).markEventProcessed(event.eventId());
        verify(repository, never()).recordFailedEvent(any(), any(), anyString(), anyString(), any());
    }

    @Test
    void storesAnUnparseableMessageWithoutAnInfiniteRetryLoop() {
        ReportEventConsumer consumer = consumer(3, 0);
        String malformed = "{not-json}";

        consumer.consume(malformed);

        verify(webhook, never()).forward(any());
        verify(repository).recordFailedEvent(isNull(), isNull(), eq(malformed), anyString(), isNull());
    }

    private ReportEventConsumer consumer(int maxAttempts, long retryDelayMs) {
        return new ReportEventConsumer(objectMapper, repository, webhook, maxAttempts, retryDelayMs, 60_000);
    }

    private static ReportEventEnvelope event() {
        return new ReportEventEnvelope(UUID.randomUUID(), UUID.randomUUID(), "ReportCreated",
                Instant.now(), new ObjectMapper().createObjectNode());
    }

    private static void assertEqualsJsonEvent(String expected, String actual) {
        assertNotNull(actual);
        try {
            org.junit.jupiter.api.Assertions.assertEquals(
                    new ObjectMapper().readTree(expected),
                    new ObjectMapper().readTree(actual));
        } catch (Exception exception) {
            throw new AssertionError("Failed failed-event JSON comparison.", exception);
        }
    }
}
