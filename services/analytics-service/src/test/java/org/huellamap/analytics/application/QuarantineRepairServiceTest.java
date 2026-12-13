package org.huellamap.analytics.application;

import org.huellamap.analytics.application.port.in.RepairQuarantineUseCase.QuarantineEntryClosedException;
import org.huellamap.analytics.application.port.in.RepairQuarantineUseCase.QuarantineEntryNotFoundException;
import org.huellamap.analytics.application.port.in.RepairQuarantineUseCase.RepairResult;
import org.huellamap.analytics.application.port.in.RepairQuarantineUseCase.RepairStatus;
import org.huellamap.analytics.application.port.out.EventLogReader;
import org.huellamap.analytics.application.port.out.ProcessedEvents;
import org.huellamap.analytics.application.port.out.QuarantineStore;
import org.huellamap.analytics.application.port.out.ReportFactsStore;
import org.huellamap.analytics.application.port.out.UnitOfWork;
import org.huellamap.analytics.domain.ClosureReason;
import org.huellamap.analytics.domain.Lifecycle;
import org.huellamap.analytics.domain.ProcessingOutcome;
import org.huellamap.analytics.domain.ReportEvent;
import org.huellamap.analytics.domain.ReportFacts;
import org.huellamap.analytics.domain.ReportStatus;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.function.Supplier;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/** Projection and repair use cases against in-memory ports. */
class QuarantineRepairServiceTest {
    private static final UUID REPORT = UUID.randomUUID();

    private final MemoryFacts facts = new MemoryFacts();
    private final MemoryInbox inbox = new MemoryInbox();
    private final MemoryQuarantine quarantine = new MemoryQuarantine();
    private final MemoryLog log = new MemoryLog();
    private final UnitOfWork direct = new UnitOfWork() {
        @Override
        public <T> T execute(Supplier<T> work) {
            return work.get();
        }

        @Override
        public <T> T read(Supplier<T> work) {
            return work.get();
        }
    };
    private final ReportProjectionService projection =
            new ReportProjectionService(facts, inbox, quarantine, position -> { }, direct);
    private final QuarantineRepairService repair = new QuarantineRepairService(quarantine, log, projection, direct);

    private static ReportEvent closed(long version, ClosureReason reason) {
        return new ReportEvent(UUID.randomUUID(), REPORT, "ReportClosed", 2, version, null, Lifecycle.closedFor(reason));
    }

    private static SourcePosition at(long offset) {
        return new SourcePosition("reports.events", 0, offset);
    }

    private static final RecordFingerprint FIRST = new RecordFingerprint(120, "a".repeat(64));
    private static final RecordFingerprint OTHER = new RecordFingerprint(120, "b".repeat(64));

    private static EventLogReader.RecordedEvent read(ReportEvent event, RecordFingerprint fingerprint) {
        return new EventLogReader.RecordedEvent(event, null, fingerprint, event.reportId(), event.eventId());
    }

    @Test
    void aConflictKeepsItsFingerprintAndARepairAfterTheConflictingStateIsGoneAppliesIt() {
        ReportEvent first = closed(1, ClosureReason.REUNITED);
        ReportEvent contradicting = closed(1, ClosureReason.EXPIRED);
        projection.project(first, at(0), OTHER);

        assertThat(projection.project(contradicting, at(1), FIRST)).isEqualTo(ProcessingOutcome.CONFLICT);
        QuarantinedEvent entry = quarantine.entries.get(0);
        assertThat(entry.reasonCode()).isEqualTo("CONFLICT");
        assertThat(entry.payloadSha256()).isEqualTo(FIRST.sha256());
        assertThat(entry.eventId()).isEqualTo(contradicting.eventId());
        assertThat(entry.aggregateVersion()).isEqualTo(1);
        assertThat(facts.get().lifecycle().reason()).isEqualTo(ClosureReason.REUNITED);

        // Still contradicts the projection: stays open, attempt recorded.
        log.put(at(1), read(contradicting, FIRST));
        assertThat(repair.retry(entry.id()).status()).isEqualTo(RepairStatus.STILL_REJECTED);
        assertThat(quarantine.find(entry.id()).orElseThrow().status()).isEqualTo(QuarantinedEvent.Status.OPEN);

        // A newer version makes the old contradiction irrelevant: the repair resolves it as stale.
        projection.project(closed(2, ClosureReason.ADOPTED), at(2), OTHER);
        RepairResult result = repair.retry(entry.id());

        assertThat(result.status()).isEqualTo(RepairStatus.REPROCESSED);
        assertThat(result.outcome()).isEqualTo(ProcessingOutcome.STALE);
        assertThat(facts.get().lifecycle().reason()).isEqualTo(ClosureReason.ADOPTED);
        assertThatThrownBy(() -> repair.retry(entry.id())).isInstanceOf(QuarantineEntryClosedException.class);
    }

    @Test
    void aRepairIsRefusedWhenTheBytesAtTheOffsetDifferAsAfterAnOffsetIsReused() {
        ReportEvent contradicting = closed(1, ClosureReason.EXPIRED);
        projection.project(closed(1, ClosureReason.REUNITED), at(0), OTHER);
        projection.project(contradicting, at(1), FIRST);
        long id = quarantine.entries.get(0).id();

        log.put(at(1), read(contradicting, OTHER));

        assertThat(repair.retry(id).status()).isEqualTo(RepairStatus.HASH_MISMATCH);
        assertThat(quarantine.find(id).orElseThrow().lastAttempt()).isEqualTo("HASH_MISMATCH");
        assertThat(facts.get().lifecycle().reason()).isEqualTo(ClosureReason.REUNITED);
    }

    @Test
    void aRepairIsRefusedWhenTheEventIdentityOrVersionDiffers() {
        ReportEvent contradicting = closed(1, ClosureReason.EXPIRED);
        projection.project(closed(1, ClosureReason.REUNITED), at(0), OTHER);
        projection.project(contradicting, at(1), FIRST);
        long id = quarantine.entries.get(0).id();

        ReportEvent otherVersion = new ReportEvent(contradicting.eventId(), REPORT, "ReportClosed", 2, 3L, null,
                Lifecycle.closedFor(ClosureReason.EXPIRED));
        log.put(at(1), read(otherVersion, FIRST));
        assertThat(repair.retry(id).status()).isEqualTo(RepairStatus.IDENTITY_MISMATCH);

        log.put(at(1), read(closed(1, ClosureReason.EXPIRED), FIRST)); // other event id
        assertThat(repair.retry(id).status()).isEqualTo(RepairStatus.IDENTITY_MISMATCH);
        assertThat(quarantine.find(id).orElseThrow().status()).isEqualTo(QuarantinedEvent.Status.OPEN);
    }

    @Test
    void anInvalidEventIsRepairedOnlyWhenTheLogStillHoldsTheSameBytes() {
        projection.quarantine(at(5), null, REPORT, "INVALID_FIELD", "bad", FIRST);
        long id = quarantine.entries.get(0).id();
        ReportEvent valid = closed(0, ClosureReason.REUNITED);

        log.put(at(5), read(valid, OTHER));
        assertThat(repair.retry(id).status()).isEqualTo(RepairStatus.HASH_MISMATCH);

        log.put(at(5), new EventLogReader.RecordedEvent(null, new InvalidReportEventException("INVALID_FIELD", "x"),
                FIRST, REPORT, null));
        assertThat(repair.retry(id)).isEqualTo(new RepairResult(RepairStatus.STILL_REJECTED, null, "INVALID_FIELD"));

        log.put(at(5), read(valid, FIRST));
        assertThat(repair.retry(id).status()).isEqualTo(RepairStatus.REPROCESSED);
        assertThat(facts.get().lifecycle().status()).isEqualTo(ReportStatus.CLOSED);
    }

    @Test
    void anEntryWithoutFingerprintIsNeverReprocessed() {
        projection.quarantine(at(7), null, null, "EMPTY_MESSAGE", "empty", RecordFingerprint.NONE);
        long id = quarantine.entries.get(0).id();
        log.put(at(7), read(closed(0, ClosureReason.REUNITED), FIRST));

        assertThat(repair.retry(id).status()).isEqualTo(RepairStatus.UNVERIFIABLE);
        assertThat(facts.get()).isNull();
    }

    @Test
    void anEventNoLongerRetainedCanOnlyBeDiscarded() {
        projection.quarantine(at(9), null, null, "INVALID_JSON", "bad", FIRST);
        long id = quarantine.entries.get(0).id();

        assertThat(repair.retry(id).status()).isEqualTo(RepairStatus.NOT_RETAINED);
        QuarantinedEvent discarded = repair.discard(id, "  Evento de prueba ");

        assertThat(discarded.status()).isEqualTo(QuarantinedEvent.Status.DISCARDED);
        assertThat(discarded.resolution()).isEqualTo("Evento de prueba");
        assertThatThrownBy(() -> repair.discard(id, null)).isInstanceOf(QuarantineEntryClosedException.class);
        assertThatThrownBy(() -> repair.retry(404)).isInstanceOf(QuarantineEntryNotFoundException.class);
    }

    @Test
    void anUnavailableLogLeavesTheEntryOpen() {
        projection.quarantine(at(11), null, null, "INVALID_JSON", "bad", FIRST);
        long id = quarantine.entries.get(0).id();
        log.unavailable = true;

        assertThatThrownBy(() -> repair.retry(id)).isInstanceOf(EventLogReader.LogUnavailableException.class);
        assertThat(quarantine.find(id).orElseThrow().status()).isEqualTo(QuarantinedEvent.Status.OPEN);
    }

    @Test
    void aDuplicateDeliveryIsRecognisedByItsEventId() {
        ReportEvent event = closed(0, ClosureReason.REUNITED);

        assertThat(projection.project(event, at(0), FIRST)).isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(projection.project(event, at(0), FIRST)).isEqualTo(ProcessingOutcome.DUPLICATE);
    }

    // ---- In-memory ports ----------------------------------------------------------------------

    private static final class MemoryFacts implements ReportFactsStore {
        private ReportFacts stored;

        ReportFacts get() {
            return stored;
        }

        @Override
        public ReportFacts lock(UUID reportId) {
            return stored != null ? stored : ReportFacts.empty(reportId);
        }

        @Override
        public void save(ReportFacts facts) {
            stored = facts;
        }
    }

    private static final class MemoryInbox implements ProcessedEvents {
        private final Map<UUID, ProcessingOutcome> outcomes = new HashMap<>();

        @Override
        public Optional<ProcessingOutcome> find(UUID eventId) {
            return Optional.ofNullable(outcomes.get(eventId));
        }

        @Override
        public boolean record(ReportEvent event, SourcePosition position, ProcessingOutcome outcome) {
            return outcomes.putIfAbsent(event.eventId(), outcome) == null;
        }

        @Override
        public void forget(UUID eventId) {
            outcomes.remove(eventId);
        }
    }

    private static final class MemoryQuarantine implements QuarantineStore {
        private final List<QuarantinedEvent> entries = new ArrayList<>();

        @Override
        public void store(QuarantinedEvent event) {
            entries.add(copy(event, (long) entries.size() + 1, event.status(), event.attempts(), event.lastAttempt(),
                    event.resolution()));
        }

        @Override
        public Optional<QuarantinedEvent> find(long id) {
            return entries.stream().filter(e -> e.id() == id).findFirst();
        }

        @Override
        public List<QuarantinedEvent> list(QuarantinedEvent.Status status, int limit) {
            return entries.stream().filter(e -> e.status() == status).limit(limit).toList();
        }

        @Override
        public long countOpen() {
            return list(QuarantinedEvent.Status.OPEN, Integer.MAX_VALUE).size();
        }

        @Override
        public void recordAttempt(long id, String outcome) {
            QuarantinedEvent e = find(id).orElseThrow();
            replace(copy(e, e.id(), e.status(), e.attempts() + 1, outcome, e.resolution()));
        }

        @Override
        public void resolve(long id, QuarantinedEvent.Status status, String resolution) {
            QuarantinedEvent e = find(id).orElseThrow();
            replace(copy(e, e.id(), status, e.attempts(), e.lastAttempt(), resolution));
        }

        private void replace(QuarantinedEvent event) {
            entries.replaceAll(e -> e.id().equals(event.id()) ? event : e);
        }

        private static QuarantinedEvent copy(QuarantinedEvent e, Long id, QuarantinedEvent.Status status, int attempts,
                                             String lastAttempt, String resolution) {
            return new QuarantinedEvent(id, e.position(), e.eventId(), e.reportId(), e.aggregateVersion(),
                    e.reasonCode(), e.detail(),
                    e.payloadBytes(), e.payloadSha256(), status, attempts, lastAttempt, resolution, e.firstSeenAt(),
                    e.resolvedAt());
        }
    }

    private static final class MemoryLog implements EventLogReader {
        private final Map<SourcePosition, RecordedEvent> records = new HashMap<>();
        boolean unavailable;

        void put(SourcePosition position, RecordedEvent event) {
            records.put(position, event);
        }

        @Override
        public RecordedEvent read(SourcePosition position) {
            if (unavailable) {
                throw new LogUnavailableException("down");
            }
            RecordedEvent event = records.get(position);
            if (event == null) {
                throw new NotRetainedException("gone");
            }
            return event;
        }
    }
}
