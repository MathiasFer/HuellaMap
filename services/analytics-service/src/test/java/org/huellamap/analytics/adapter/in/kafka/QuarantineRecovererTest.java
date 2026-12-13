package org.huellamap.analytics.adapter.in.kafka;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.huellamap.analytics.application.InvalidReportEventException;
import org.huellamap.analytics.application.RecordFingerprint;
import org.huellamap.analytics.application.SourcePosition;
import org.huellamap.analytics.application.port.in.ProjectReportEventUseCase;
import org.huellamap.analytics.domain.ProcessingOutcome;
import org.huellamap.analytics.domain.ReportEvent;
import org.huellamap.analytics.support.Events;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.kafka.listener.ListenerExecutionFailedException;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class QuarantineRecovererTest {
    private final List<Object[]> quarantined = new ArrayList<>();
    private final ProjectReportEventUseCase projector = new ProjectReportEventUseCase() {
        @Override
        public ProcessingOutcome project(ReportEvent event, SourcePosition position, RecordFingerprint fingerprint) {
            throw new UnsupportedOperationException();
        }

        @Override
        public void quarantine(SourcePosition position, UUID eventId, UUID reportId, String reasonCode, String detail,
                               RecordFingerprint fingerprint) {
            quarantined.add(new Object[]{position, eventId, reasonCode, fingerprint.bytes(), fingerprint.sha256(),
                    reportId});
        }
    };
    private final QuarantineRecoverer recoverer = new QuarantineRecoverer(projector, Events.JSON, null, null);

    private static final String KEY = "3c9e1f20-7a4b-4c1d-8e2f-5a6b7c8d9e01";

    private static ConsumerRecord<String, String> record(String value) {
        return record(KEY, value);
    }

    private static ConsumerRecord<String, String> record(String key, String value) {
        return new ConsumerRecord<>("reports.events", 2, 41, key, value);
    }

    @Test
    void permanentFailuresAreQuarantinedWithCoordinatesAndHashButNoBody() {
        String body = "{\"eventId\":\"6f0d7a52-2b1e-4d8f-9a51-0a1b2c3d4e01\",\"payload\":{\"description\":\"Llamar 099\"}}";
        Exception failure = new ListenerExecutionFailedException("listener",
                new InvalidReportEventException("INVALID_FIELD", "bad"));

        recoverer.accept(record(body), failure);

        Object[] entry = quarantined.get(0);
        assertThat(entry[0]).isEqualTo(new SourcePosition("reports.events", 2, 41));
        assertThat(entry[1]).isEqualTo(UUID.fromString("6f0d7a52-2b1e-4d8f-9a51-0a1b2c3d4e01"));
        assertThat(entry[2]).isEqualTo("INVALID_FIELD");
        assertThat(entry[3]).isEqualTo(body.getBytes(java.nio.charset.StandardCharsets.UTF_8).length);
        assertThat((String) entry[4]).hasSize(64).isEqualTo(Payloads.sha256(body));
        assertThat(entry[5]).isEqualTo(UUID.fromString(KEY));
    }

    @Test
    void anEventIdOrKeyThatIsNotACanonicalUuidIsNotKept() {
        recoverer.accept(record("not-a-uuid", "{\"eventId\":\"not-a-uuid\"}"),
                new InvalidReportEventException("INVALID_FIELD", "bad"));
        recoverer.accept(record("1-1-1-1-1", "{\"eventId\":\"1-1-1-1-1\"}"),
                new InvalidReportEventException("INVALID_FIELD", "bad"));

        assertThat(quarantined).hasSize(2).allSatisfy(entry -> {
            assertThat(entry[1]).isNull();
            assertThat(entry[5]).isNull();
        });
    }

    @Test
    void transientFailuresAreNeverQuarantinedAndKeepTheRecordUncommitted() {
        Exception failure = new ListenerExecutionFailedException("listener",
                new DataAccessResourceFailureException("database down"));

        assertThat(FailureClassifier.kind(failure)).isEqualTo(FailureClassifier.Kind.TRANSIENT);
        assertThat(FailureClassifier.category(failure)).isEqualTo("database-unavailable");
        assertThatThrownBy(() -> recoverer.accept(record("{}"), failure))
                .isInstanceOf(QuarantineRecoverer.PartitionSuspendedException.class);
        assertThat(quarantined).isEmpty();
    }

    @Test
    void unknownFailuresAreTransientSoNoEventIsDropped() {
        assertThat(FailureClassifier.kind(new IllegalStateException("bug"))).isEqualTo(FailureClassifier.Kind.TRANSIENT);
        assertThat(FailureClassifier.category(new IllegalStateException("bug"))).isEqualTo("unexpected");
    }
}
