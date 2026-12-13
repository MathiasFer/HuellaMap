package org.huellamap.search.support;

import org.huellamap.search.application.IndexOperation;
import org.huellamap.search.application.IndexSynchronizer;
import org.huellamap.search.application.PermanentIndexingException;
import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.ReportProjectionService;
import org.huellamap.search.application.SourcePosition.SourcePartition;
import org.huellamap.search.application.port.out.DeadLetterStore;
import org.huellamap.search.application.port.out.GenerationRegistry;
import org.huellamap.search.application.port.out.PendingIndexOperations;
import org.huellamap.search.application.port.out.ProjectionLedger;
import org.huellamap.search.application.port.out.ReportIndexWriter;
import org.huellamap.search.application.port.out.UnitOfWork;
import org.huellamap.search.domain.ProcessingOutcome;
import org.huellamap.search.domain.ProjectionState;
import org.huellamap.search.domain.ReportEvent;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.function.Consumer;
import java.util.function.Supplier;
import java.util.function.Predicate;

/**
 * In-memory adapters for application tests. The unit of work snapshots and restores every
 * transactional store, and the index follows Elasticsearch external_gte semantics.
 */
public final class InMemoryProjection {
    public final Ledger ledger = new Ledger();
    public final Operations operations = new Operations();
    public final Registry registry = new Registry();
    public final Index index = new Index();
    public final DeadLetters deadLetters = new DeadLetters();
    public final Transactions transactions = new Transactions();
    public final IndexSynchronizer synchronizer = new IndexSynchronizer(operations, index, deadLetters);
    public final ReportProjectionService service =
            new ReportProjectionService(ledger, operations, registry, synchronizer, deadLetters, transactions);

    public InMemoryProjection(ProjectionTarget active) {
        registry.statuses.put(active, GenerationRegistry.Status.ACTIVE);
    }

    public static final class Ledger implements ProjectionLedger {
        Map<String, ProjectionState> states = new HashMap<>();
        Set<String> processed = new HashSet<>();
        public final List<ProcessingOutcome> outcomes = new ArrayList<>();
        public RuntimeException failOnRecord;

        @Override
        public ProjectionState lock(ProjectionTarget target, UUID reportId) {
            return states.computeIfAbsent(target.indexName() + reportId, key -> ProjectionState.unknown(reportId));
        }

        @Override
        public boolean isProcessed(ProjectionTarget target, UUID eventId) {
            return processed.contains(target.indexName() + eventId);
        }

        @Override
        public void record(ProjectionTarget target, ReportEvent event, ProjectionState state, ProcessingOutcome outcome) {
            if (failOnRecord != null) {
                RuntimeException failure = failOnRecord;
                failOnRecord = null;
                throw failure;
            }
            states.put(target.indexName() + state.reportId(), state);
            processed.add(target.indexName() + event.eventId());
            outcomes.add(outcome);
        }

        public ProjectionState state(ProjectionTarget target, UUID reportId) {
            return states.get(target.indexName() + reportId);
        }

        public boolean processed(ProjectionTarget target, UUID eventId) {
            return isProcessed(target, eventId);
        }
    }

    public static final class Operations implements PendingIndexOperations {
        Map<Key, IndexOperation> pending = new LinkedHashMap<>();
        final Set<Key> rejected = new HashSet<>();

        @Override
        public void enqueue(IndexOperation operation) {
            Key key = new Key(operation.target(), operation.reportId());
            pending.put(key, operation);
            rejected.remove(key);
        }

        @Override
        public boolean process(ProjectionTarget target, UUID reportId, Predicate<IndexOperation> apply) {
            Key key = new Key(target, reportId);
            IndexOperation operation = pending.get(key);
            if (operation == null || rejected.contains(key)) {
                return false;
            }
            if (!apply.test(operation)) {
                rejected.add(key);
                return false;
            }
            pending.remove(new Key(target, reportId));
            return true;
        }

        @Override
        public boolean hasUnfinished(ProjectionTarget target) {
            return pending.keySet().stream().anyMatch(key -> key.target().equals(target));
        }

        @Override
        public void rearm(IndexOperation operation) {
            Key key = new Key(operation.target(), operation.reportId());
            IndexOperation current = pending.get(key);
            if (current != null && current.version() == operation.version() &&
                    java.util.Objects.equals(current.document(), operation.document())) {
                rejected.remove(key);
            }
        }

        @Override
        public boolean processRejected(ProjectionTarget target, UUID reportId, long version,
                                       Predicate<IndexOperation> apply) {
            Key key = new Key(target, reportId);
            IndexOperation current = pending.get(key);
            if (current == null || current.version() != version || !rejected.remove(key)) {
                return false;
            }
            try {
                return process(target, reportId, apply);
            } catch (RuntimeException failure) {
                rejected.add(key);
                throw failure;
            }
        }

        @Override
        public List<Key> oldest(int limit) {
            return pending.keySet().stream().filter(key -> !rejected.contains(key)).limit(limit).toList();
        }

        @Override
        public List<Key> oldest(ProjectionTarget target, int limit) {
            return pending.keySet().stream()
                    .filter(key -> key.target().equals(target) && !rejected.contains(key)).limit(limit).toList();
        }

        @Override
        public long count() {
            return pending.size();
        }
    }

    public static final class Registry implements GenerationRegistry {
        public final Map<ProjectionTarget, Status> statuses = new LinkedHashMap<>();
        public final Map<ProjectionTarget, Map<SourcePartition, Long>> barriers = new HashMap<>();
        public Runnable onRegister = () -> { };
        public Runnable afterAliasSwitch = () -> { };

        @Override
        public List<ProjectionTarget> lockWriteTargets() {
            return statuses.entrySet().stream()
                    .filter(entry -> entry.getValue() == Status.ACTIVE || entry.getValue() == Status.BUILDING)
                    .map(Map.Entry::getKey).toList();
        }

        @Override
        public Optional<ProjectionTarget> active() {
            return statuses.entrySet().stream().filter(entry -> entry.getValue() == Status.ACTIVE)
                    .map(Map.Entry::getKey).findFirst();
        }

        @Override
        public Optional<Generation> find(ProjectionTarget target) {
            return Optional.ofNullable(statuses.get(target))
                    .map(status -> new Generation(target, status, barriers.getOrDefault(target, Map.of())));
        }

        @Override
        public void bootstrap(ProjectionTarget target) {
            if (active().isEmpty()) {
                statuses.put(target, Status.ACTIVE);
            }
        }

        @Override
        public Generation register(ProjectionTarget target, Supplier<Map<SourcePartition, Long>> logEnd) {
            if (!statuses.containsKey(target)) {
                onRegister.run();
                statuses.put(target, Status.BUILDING);
                barriers.put(target, Map.copyOf(logEnd.get()));
            }
            return find(target).orElseThrow();
        }

        @Override
        public void promote(ProjectionTarget target, Runnable switchReads) {
            if (statuses.get(target) != Status.BUILDING) {
                throw new IllegalStateException("not building");
            }
            switchReads.run();
            afterAliasSwitch.run();
            active().ifPresent(previous -> statuses.put(previous, Status.RETIRED));
            statuses.put(target, Status.ACTIVE);
        }

        @Override
        public void abandon(ProjectionTarget target, Consumer<ProjectionTarget> restoreReads) {
            restoreReads.accept(active().orElseThrow());
            statuses.put(target, Status.ABANDONED);
        }

        @Override
        public ProjectionTarget reconcileReads(Consumer<ProjectionTarget> switchReads) {
            ProjectionTarget target = active().orElseThrow();
            switchReads.accept(target);
            return target;
        }
    }

    /** Elasticsearch external_gte semantics, including version tombstones for deletes. */
    public static final class Index implements ReportIndexWriter {
        public final Map<String, Long> versions = new HashMap<>();
        public final Map<String, Boolean> present = new HashMap<>();
        public final Map<String, IndexOperation> documents = new HashMap<>();
        public int writes;
        public int failuresToInject;
        public boolean rejectPermanently;

        @Override
        public Result apply(IndexOperation operation) {
            if (failuresToInject > 0) {
                failuresToInject--;
                throw new IllegalStateException("index unavailable");
            }
            if (rejectPermanently) {
                throw new PermanentIndexingException("mapper_parsing_exception", null);
            }
            String key = operation.target().indexName() + operation.reportId();
            Long current = versions.get(key);
            if (current != null && operation.version() < current) {
                return Result.SUPERSEDED;
            }
            writes++;
            versions.put(key, operation.version());
            present.put(key, !operation.isDelete());
            documents.put(key, operation);
            return Result.WRITTEN;
        }

        public boolean contains(ProjectionTarget target, UUID reportId) {
            return present.getOrDefault(target.indexName() + reportId, false);
        }

        public Long version(ProjectionTarget target, UUID reportId) {
            return versions.get(target.indexName() + reportId);
        }

        public String description(ProjectionTarget target, UUID reportId) {
            return documents.get(target.indexName() + reportId).document().description();
        }
    }

    public static final class DeadLetters implements DeadLetterStore {
        public List<DeadLetter> letters = new ArrayList<>();

        @Override
        public void store(DeadLetter letter) {
            letters.add(letter);
        }
    }

    /** Snapshot/rollback of the transactional stores to emulate one database transaction. */
    public final class Transactions implements UnitOfWork {
        @Override
        public <T> T execute(Supplier<T> work) {
            Map<String, ProjectionState> states = new HashMap<>(ledger.states);
            Set<String> processed = new HashSet<>(ledger.processed);
            Map<PendingIndexOperations.Key, IndexOperation> pending = new LinkedHashMap<>(operations.pending);
            List<DeadLetterStore.DeadLetter> letters = new ArrayList<>(deadLetters.letters);
            try {
                return work.get();
            } catch (RuntimeException failure) {
                ledger.states = states;
                ledger.processed = processed;
                operations.pending = pending;
                deadLetters.letters = letters;
                throw failure;
            }
        }
    }
}
