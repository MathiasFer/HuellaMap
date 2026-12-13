package org.huellamap.search.application.port.out;

import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.SourcePosition.SourcePartition;

import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Consumer;
import java.util.function.Supplier;

/**
 * Durable record of index generations, used to switch generations without losing events.
 *
 * <p>The live consumer handles each event under a shared lock on the registry and writes it to
 * every ACTIVE and BUILDING generation in that same transaction. Registering a generation takes
 * the exclusive lock and, while holding it, captures the end offset of every partition as the
 * barrier. Every event below the barrier is replayed by the rebuild; every event at or after it
 * is handled by the live consumer after the registration committed, so it is written to the new
 * generation too. The two ranges cover the log with no gap, whether or not the live consumer is
 * running.
 */
public interface GenerationRegistry {

    /** Takes the shared lock (until the unit of work ends) and returns the generations to write. */
    List<ProjectionTarget> lockWriteTargets();

    Optional<ProjectionTarget> active();

    Optional<Generation> find(ProjectionTarget target);

    /** Makes {@code target} ACTIVE when there is no active generation yet. */
    void bootstrap(ProjectionTarget target);

    /**
     * Registers a BUILDING generation with the barrier read from {@code logEnd} under the
     * exclusive lock, or returns the existing registration unchanged.
     */
    Generation register(ProjectionTarget target, Supplier<Map<SourcePartition, Long>> logEnd);

    /**
     * Under the exclusive lock runs {@code switchReads}, then makes {@code target} ACTIVE and the
     * previous generation RETIRED in the same transaction.
     */
    void promote(ProjectionTarget target, Runnable switchReads);

    /** Stops dual writes to a BUILDING generation that will not be promoted. */
    void abandon(ProjectionTarget target, Consumer<ProjectionTarget> restoreReads);

    ProjectionTarget reconcileReads(Consumer<ProjectionTarget> switchReads);

    enum Status {
        ACTIVE,
        BUILDING,
        RETIRED,
        ABANDONED
    }

    /** @param barrier per partition, the first offset the live consumer writes to this generation */
    record Generation(ProjectionTarget target, Status status, Map<SourcePartition, Long> barrier) {
        public Generation {
            barrier = Map.copyOf(barrier);
        }

        /** True when the replay has handled every offset below the barrier on every partition. */
        public boolean barrierReachedBy(Map<SourcePartition, Long> replayPositions) {
            return barrier.entrySet().stream().allMatch(entry ->
                    replayPositions.getOrDefault(entry.getKey(), -1L) >= entry.getValue());
        }
    }
}
