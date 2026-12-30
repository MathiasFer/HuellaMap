package org.huellamap.organizations.adapter.out.messaging;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.organizations.application.Ports;
import org.huellamap.organizations.config.OrganizationProperties;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageBuilder;
import org.springframework.amqp.core.MessageDeliveryMode;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

/** Sends organization.batch.requested (contracts/events/organization). It has identifiers only. */
@Component
public class RabbitBatchQueue implements Ports.BatchQueue {
    public static final String EVENT = "organization.batch.requested";
    private final RabbitTemplate rabbit;
    private final ObjectMapper json;
    private final OrganizationProperties.Batches route;

    public RabbitBatchQueue(RabbitTemplate rabbit, ObjectMapper json, OrganizationProperties properties) {
        this.rabbit = rabbit;
        this.json = json;
        this.route = properties.batches();
    }

    @Override
    public void send(UUID organizationId, UUID batchId, int delivery) {
        String eventId = UUID.randomUUID().toString();
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("schemaVersion", 1);
        payload.put("organizationId", organizationId);
        payload.put("batchId", batchId);
        payload.put("delivery", delivery);
        payload.put("correlationId", batchId);
        Map<String, Object> event = new LinkedHashMap<>();
        event.put("eventId", eventId);
        event.put("eventType", EVENT);
        event.put("aggregateId", batchId);
        event.put("occurredAt", Instant.now().toString());
        event.put("payload", payload);
        try {
            Message message = MessageBuilder.withBody(json.writeValueAsBytes(event)).setContentType("application/json")
                    .setDeliveryMode(MessageDeliveryMode.PERSISTENT).setMessageId(eventId).setType(EVENT)
                    .setCorrelationId(batchId.toString())
                    .setHeader("idempotency-key", organizationId + "/" + batchId + "/" + delivery).build();
            CorrelationData confirmation = new CorrelationData(eventId);
            rabbit.send(route.exchange(), route.routingKey(), message, confirmation);
            boolean accepted = confirmation.getFuture().get(5, TimeUnit.SECONDS).isAck();
            if (!accepted || confirmation.getReturned() != null) {
                throw new IllegalStateException("The broker did not accept the message");
            }
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(exception);
        } catch (JsonProcessingException | java.util.concurrent.ExecutionException
                 | java.util.concurrent.TimeoutException exception) {
            throw new IllegalStateException(exception);
        }
    }
}
