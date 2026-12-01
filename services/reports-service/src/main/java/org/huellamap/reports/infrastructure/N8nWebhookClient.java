package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import java.time.Duration;

@Component
public class N8nWebhookClient {
    private final RestClient client;
    private final ObjectMapper objectMapper;
    private final String webhookUrl;
    private final String webhookSecret;

    public N8nWebhookClient(
            ObjectMapper objectMapper,
            @Value("${huellamap.events.n8n-webhook-url}") String webhookUrl,
            @Value("${huellamap.events.n8n-webhook-secret:}") String webhookSecret) {
        this.objectMapper = objectMapper;
        this.webhookUrl = webhookUrl;
        this.webhookSecret = webhookSecret;
        org.springframework.http.client.SimpleClientHttpRequestFactory factory =
                new org.springframework.http.client.SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(Duration.ofSeconds(3));
        factory.setReadTimeout(Duration.ofSeconds(10));
        this.client = RestClient.builder().requestFactory(factory).build();
    }

    public void forward(ReportEventEnvelope event) {
        if (webhookSecret.isBlank()) {
            throw new IllegalStateException("The internal n8n webhook secret is not configured.");
        }
        try {
            String json = objectMapper.writeValueAsString(event);
            client.post()
                    .uri(webhookUrl)
                    .header("X-HuellaMap-Webhook-Secret", webhookSecret)
                    .header("Idempotency-Key", event.eventId().toString())
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(json)
                    .retrieve()
                    .toBodilessEntity();
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException("Could not serialize the internal report event.", exception);
        } catch (RestClientException exception) {
            throw new IllegalStateException("The internal n8n webhook delivery failed.", exception);
        }
    }
}
