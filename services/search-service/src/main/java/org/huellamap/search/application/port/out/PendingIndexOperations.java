package org.huellamap.search.application.port.out;

import org.huellamap.search.application.IndexOperation;
import org.huellamap.search.application.ProjectionTarget;

import java.util.List;
import java.util.UUID;
import java.util.function.Predicate;

/**
 * Durable queue of index operations, at most one per report and generation (the latest
 * accepted change replaces an older pending one).
 */
public interface PendingIndexOperations {

    /** Must run inside the {@link UnitOfWork} that records the ledger decision. */
    void enqueue(IndexOperation operation);

    /**
     * Runs {@code apply} on the pending operation of one report while holding an exclusive lock
     * on it. A true result deletes the row. A false result retains it as rejected. An exception
     * keeps it pending for retry.
     *
     * @return {@code false} if there was nothing to do or another worker holds the operation
     */
    boolean process(ProjectionTarget target, UUID reportId, Predicate<IndexOperation> apply);

    boolean hasUnfinished(ProjectionTarget target);

    /** Rearms a rejected operation only when the replay describes the same current change. */
    void rearm(IndexOperation operation);

    boolean processRejected(ProjectionTarget target, UUID reportId, long version, Predicate<IndexOperation> apply);

    List<Key> oldest(int limit);

    List<Key> oldest(ProjectionTarget target, int limit);

    long count();

    record Key(ProjectionTarget target, UUID reportId) {
    }
}
