package org.huellamap.reports.external;

import org.huellamap.reports.external.AssessedPostReader.InvalidMessage;
import org.huellamap.reports.external.ExternalProperties.Route;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageBuilder;
import org.springframework.amqp.core.MessageDeliveryMode;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

import java.util.UUID;
import java.util.concurrent.TimeUnit;

/** The message is acknowledged when this method ends, so what fails is first in the retry or the dead-letter queue. */
@Component
@ConditionalOnProperty(name = "huellamap.external.enabled", havingValue = "true")
class ExternalPostListener {
    private static final Logger LOGGER = LoggerFactory.getLogger(ExternalPostListener.class);
    private static final int[] DELAY_SECONDS = {10, 30, 90, 270};

    private final AssessedPostReader reader;
    private final ExternalPostService posts;
    private final RabbitTemplate rabbit;
    private final ExternalProperties properties;

    ExternalPostListener(AssessedPostReader reader, ExternalPostService posts, RabbitTemplate rabbit, ExternalProperties properties) {
        this.reader = reader;
        this.posts = posts;
        this.rabbit = rabbit;
        this.properties = properties;
    }

    @RabbitListener(queues = "${huellamap.external.queue}")
    void receive(Message message) {
        int attempt = message.getMessageProperties().getHeader("x-attempt") instanceof Integer count && count > 0 ? count : 1;
        try {
            boolean stored = posts.receive(reader.read(message.getBody()));
            LOGGER.info("External post message, attempt {}: {}", attempt, stored ? "stored" : "repeated");
        } catch (InvalidMessage exception) {
            forward(message, properties.deadLetterRoute(), attempt, exception.getMessage(), null);
        } catch (RuntimeException exception) {
            // The class only, because the text of an error can repeat the content.
            String reason = "processing_" + exception.getClass().getSimpleName();
            boolean last = attempt > DELAY_SECONDS.length;
            forward(message, last ? properties.deadLetterRoute() : properties.retryRoute(), last ? attempt : attempt + 1, reason,
                    last ? null : DELAY_SECONDS[attempt - 1]);
        }
    }

    private void forward(Message message, Route route, int attempt, String reason, Integer delaySeconds) {
        var copy = MessageBuilder.withBody(message.getBody()).copyProperties(message.getMessageProperties())
                .setDeliveryMode(MessageDeliveryMode.PERSISTENT).setHeader("x-attempt", attempt).setHeader("x-failure-reason", reason);
        // The identity stays, but the marks of the broker belong to the earlier queue.
        message.getMessageProperties().getHeaders().keySet().stream().filter(name -> name.startsWith("x-death")
                || name.startsWith("x-first-death") || name.startsWith("x-last-death") || name.equals("x-delivery-count")).forEach(copy::removeHeader);
        copy.setExpiration(delaySeconds == null ? null : String.valueOf(delaySeconds * 1000));
        CorrelationData confirmation = new CorrelationData(UUID.randomUUID().toString());
        rabbit.send(route.exchange(), route.key(), copy.build(), confirmation);
        try {
            boolean accepted = confirmation.getFuture().get(10, TimeUnit.SECONDS).isAck();
            if (!accepted || confirmation.getReturned() != null) {
                throw new IllegalStateException("The broker did not accept the message");
            }
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("Interrupted while forwarding a message");
        } catch (java.util.concurrent.ExecutionException | java.util.concurrent.TimeoutException exception) {
            throw new IllegalStateException("The broker did not confirm the message");
        }
        LOGGER.warn("External post message, attempt {}: {} ({})", attempt, delaySeconds == null ? "dead letter" : "retry", reason);
    }
}
