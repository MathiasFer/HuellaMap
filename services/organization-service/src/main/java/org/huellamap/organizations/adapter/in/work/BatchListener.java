package org.huellamap.organizations.adapter.in.work;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.organizations.adapter.out.messaging.RabbitBatchQueue;
import org.huellamap.organizations.application.BatchService;
import org.springframework.amqp.AmqpRejectAndDontRequeueException;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.util.UUID;

@Component
public class BatchListener {
    private final BatchService batches;
    private final ObjectMapper json;

    public BatchListener(BatchService batches, ObjectMapper json) {
        this.batches = batches;
        this.json = json;
    }

    /** The message only says what to do. Permission, owner and rows are read from the database. */
    @RabbitListener(id = "batches", queues = "${huellamap.organizations.batches.queue}",
            autoStartup = "${huellamap.organizations.batches.enabled}")
    public void receive(Message message) {
        UUID organization;
        UUID batch;
        int delivery;
        try {
            JsonNode event = json.readTree(message.getBody());
            JsonNode payload = event.path("payload");
            if (!RabbitBatchQueue.EVENT.equals(event.path("eventType").asText())
                    || payload.path("schemaVersion").asInt() != 1 || !payload.path("delivery").isInt()) {
                throw new IllegalArgumentException("Unknown message");
            }
            organization = UUID.fromString(payload.path("organizationId").asText());
            batch = UUID.fromString(payload.path("batchId").asText());
            delivery = payload.path("delivery").asInt();
        } catch (IOException | RuntimeException exception) {
            // Without the cause, which could repeat part of the message in the logs.
            throw new AmqpRejectAndDontRequeueException("INVALID_MESSAGE");
        }
        batches.process(organization, batch, delivery);
    }
}
