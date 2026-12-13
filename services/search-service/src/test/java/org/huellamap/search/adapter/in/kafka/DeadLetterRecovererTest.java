package org.huellamap.search.adapter.in.kafka;

import co.elastic.clients.elasticsearch._types.ElasticsearchException;
import co.elastic.clients.elasticsearch._types.ErrorResponse;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.huellamap.search.application.InvalidReportEventException;
import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.SourcePosition;
import org.huellamap.search.application.port.in.ProjectReportEventUseCase;
import org.huellamap.search.application.port.out.DeadLetterStore;
import org.huellamap.search.domain.ProcessingOutcome;
import org.huellamap.search.domain.ReportEvent;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.kafka.listener.ListenerExecutionFailedException;

import java.io.UncheckedIOException;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class DeadLetterRecovererTest {
    private final List<DeadLetterStore.DeadLetter> stored = new ArrayList<>();
    private final ProjectReportEventUseCase projector = new QuarantineOnly(stored);
    private final DeadLetterRecoverer recoverer = new DeadLetterRecoverer(projector, new ObjectMapper(), null, null);

    @Test
    void quarantinesPermanentFailuresWithoutTheMessageBody() {
        String eventId = UUID.randomUUID().toString();
        String body = "{\"eventId\":\"" + eventId + "\",\"payload\":{\"description\":\"teléfono 0999999999\"}}";
        ConsumerRecord<String, String> record = new ConsumerRecord<>("reports.events", 2, 41L, "key", body);
        Exception wrapped = new ListenerExecutionFailedException("listener failed",
                new InvalidReportEventException("MISSING_FIELD", "payload.report is required."));

        recoverer.accept(record, wrapped);

        assertThat(stored).singleElement().satisfies(letter -> {
            assertThat(letter.position()).isEqualTo(new SourcePosition("reports.events", 2, 41L));
            assertThat(letter.eventId()).isEqualTo(eventId);
            assertThat(letter.reasonCode()).isEqualTo("MISSING_FIELD");
            assertThat(letter.payloadSha256()).isEqualTo(DeadLetterRecoverer.hash(body)).hasSize(64);
            assertThat(letter.payloadBytes()).isEqualTo(body.getBytes(java.nio.charset.StandardCharsets.UTF_8).length);
            assertThat(letter.toString()).doesNotContain("0999999999");
        });
    }

    @Test
    void neverKeepsNonUuidContentFromTheEventIdField() {
        recoverer.accept(new ConsumerRecord<>("t", 0, 0L, null, "{\"eventId\":\"mi correo es x@y.z\"}"),
                new InvalidReportEventException("INVALID_FIELD", "eventId must be a UUID."));

        assertThat(stored.get(0).eventId()).isNull();
    }

    @Test
    void transientFailuresAreNeverQuarantinedNorCommitted() {
        for (Exception transientFailure : List.of(
                new DataAccessResourceFailureException("db down"),
                new UncheckedIOException(new java.io.IOException("connection refused")),
                new ElasticsearchException("index", ErrorResponse.of(e -> e.status(503)
                        .error(c -> c.type("unavailable").reason("x")))),
                new NullPointerException("unexpected bug"))) {
            assertThatThrownBy(() -> recoverer.accept(new ConsumerRecord<>("t", 0, 0L, null, "{}"),
                    new ListenerExecutionFailedException("failed", transientFailure)))
                    .isInstanceOf(DeadLetterRecoverer.ConsumerSuspendedException.class);
        }
        assertThat(stored).isEmpty();
    }

    @Test
    void storeFailurePropagatesSoTheOffsetIsNotCommitted() {
        DeadLetterRecoverer failing = new DeadLetterRecoverer(new QuarantineOnly(null), new ObjectMapper(), null, null);

        assertThatThrownBy(() -> failing.accept(new ConsumerRecord<>("t", 0, 0L, null, "{}"),
                new InvalidReportEventException("INVALID_JSON", "x")))
                .hasMessage("database down");
    }

    @Test
    void classifiesFailures() {
        assertThat(FailureClassifier.kind(new ListenerExecutionFailedException("x",
                new InvalidReportEventException("INVALID_JSON", "x")))).isEqualTo(FailureClassifier.Kind.PERMANENT);
        assertThat(FailureClassifier.kind(new IllegalStateException("x"))).isEqualTo(FailureClassifier.Kind.TRANSIENT);
        assertThat(FailureClassifier.category(new DataAccessResourceFailureException("x"))).isEqualTo("database-unavailable");
        assertThat(FailureClassifier.category(new UncheckedIOException(new java.io.IOException()))).isEqualTo("index-unavailable");
        assertThat(FailureClassifier.category(new IllegalStateException())).isEqualTo("unexpected");
    }

    /** Use case stub that only supports quarantine; {@code null} store simulates a database failure. */
    private record QuarantineOnly(List<DeadLetterStore.DeadLetter> store) implements ProjectReportEventUseCase {
        @Override
        public ProcessingOutcome project(ReportEvent event, SourcePosition position) {
            throw new UnsupportedOperationException();
        }

        @Override
        public ProcessingOutcome replay(ReportEvent event, ProjectionTarget target, SourcePosition position) {
            throw new UnsupportedOperationException();
        }

        @Override
        public void quarantine(SourcePosition position, String eventId, String reasonCode, String detail,
                               Integer payloadBytes, String payloadSha256) {
            if (store == null) {
                throw new IllegalStateException("database down");
            }
            store.add(new DeadLetterStore.DeadLetter(position, eventId, null, reasonCode, detail, payloadBytes,
                    payloadSha256));
        }
    }
}
