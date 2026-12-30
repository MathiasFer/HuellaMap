package org.huellamap.reports.external;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.external.ExternalProperties.Route;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageBuilder;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.web.server.ResponseStatusException;

import java.time.Duration;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class ExternalPostListenerTest {
    private final ExternalPostService posts = mock(ExternalPostService.class);
    private final RabbitTemplate rabbit = mock(RabbitTemplate.class);
    private boolean accepted = true;

    private static ExternalProperties properties(boolean allowed) {
        return new ExternalProperties(true, "work", new Route("delay", "retry"), new Route("dead", "reports"), allowed, 0.85, 0.9, Duration.ofDays(30));
    }

    @BeforeEach
    void broker() {
        when(posts.receive(any())).thenThrow(new QueryTimeoutException("contenido privado"));
        doAnswer(call -> {
            call.<CorrelationData>getArgument(3).getFuture().complete(new CorrelationData.Confirm(accepted, null));
            return null;
        }).when(rabbit).send(anyString(), anyString(), any(Message.class), any(CorrelationData.class));
    }

    private void receive(int attempt) throws Exception {
        new ExternalPostListener(new AssessedPostReader(new ObjectMapper()), posts, rabbit, properties(false)).receive(
                MessageBuilder.withBody(AssessedPosts.post().bytes()).setMessageId("m1").setHeader("x-attempt", attempt).setHeader("x-death", "old").build());
    }

    @Test
    void aTemporaryFailureWaitsAndTheFifthOneIsADeadLetter() throws Exception {
        receive(1);
        var sent = ArgumentCaptor.forClass(Message.class);
        verify(rabbit).send(eq("delay"), eq("retry"), sent.capture(), any(CorrelationData.class));
        var properties = sent.getValue().getMessageProperties();
        assertThat(properties.getExpiration()).isEqualTo("10000");
        assertThat(properties.getMessageId()).isEqualTo("m1");
        assertThat(properties.getHeaders()).containsEntry("x-attempt", 2).containsEntry("x-failure-reason", "processing_QueryTimeoutException")
                .doesNotContainKey("x-death");
        receive(5);
        verify(rabbit).send(eq("dead"), eq("reports"), sent.capture(), any(CorrelationData.class));
        assertThat(sent.getValue().getMessageProperties().getExpiration()).isNull();
    }

    @Test
    void theMessageIsNotAcknowledgedIfItCannotBeForwarded() {
        accepted = false;
        assertThatThrownBy(() -> receive(1)).isInstanceOf(IllegalStateException.class);
    }

    @Test
    void anAdministratorCannotEnableWhatTheOwnerDidNotApprove() {
        var service = new ExternalPostService(mock(ExternalPostRepository.class), mock(ReportRepository.class), properties(false), 30);
        assertThatThrownBy(() -> service.autoPublish(true, UUID.randomUUID())).isInstanceOf(ResponseStatusException.class).hasMessageContaining("409");
        assertThat(service.autoPublish(false, UUID.randomUUID()).allowed()).isFalse();
    }
}
