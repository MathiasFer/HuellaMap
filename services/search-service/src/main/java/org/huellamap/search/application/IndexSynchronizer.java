package org.huellamap.search.application;

import org.huellamap.search.application.port.out.DeadLetterStore;
import org.huellamap.search.application.port.out.PendingIndexOperations;
import org.huellamap.search.application.port.out.ReportIndexWriter;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.UUID;

/**
 * Brings Elasticsearch in line with decisions already committed in the ledger. Each pending
 * operation is applied under a row lock with its external version, so concurrent workers, retries
 * and crash recovery can neither regress nor lose a change.
 */
public class IndexSynchronizer {
    private static final Logger LOGGER = LoggerFactory.getLogger(IndexSynchronizer.class);

    private final PendingIndexOperations operations;
    private final ReportIndexWriter index;
    private final DeadLetterStore deadLetters;

    public IndexSynchronizer(PendingIndexOperations operations, ReportIndexWriter index, DeadLetterStore deadLetters) {
        this.operations = operations;
        this.index = index;
        this.deadLetters = deadLetters;
    }

    /**
     * Applies the pending operation of one report, if any. Transient failures propagate, so the
     * event that produced the operation is not acknowledged and the operation stays queued.
     */
    public void flush(ProjectionTarget target, UUID reportId) {
        operations.process(target, reportId, this::apply);
    }

    public void repair(ProjectionTarget target, UUID reportId, long version) {
        if (!operations.processRejected(target, reportId, version, this::apply)) {
            throw new IllegalStateException("No repaired operation: no matching rejected version, locked, or still rejected.");
        }
    }

    void flushGeneration(ProjectionTarget target, int limit) {
        for (PendingIndexOperations.Key key : operations.oldest(target, limit)) {
            flush(target, key.reportId());
        }
    }

    /** Recovery sweep for operations whose event was already acknowledged or whose worker died. */
    public int flushPending(int limit) {
        int applied = 0;
        for (PendingIndexOperations.Key key : operations.oldest(limit)) {
            try {
                if (operations.process(key.target(), key.reportId(), this::apply)) {
                    applied++;
                }
            } catch (RuntimeException failure) {
                LOGGER.warn("Pending index operation for report {} in {} is still failing: {}",
                        key.reportId(), key.target().indexName(), failure.getClass().getSimpleName());
                break; // The index is probably unavailable; the next sweep tries again.
            }
        }
        return applied;
    }

    private boolean apply(IndexOperation operation) {
        try {
            if (index.apply(operation) == ReportIndexWriter.Result.SUPERSEDED) {
                LOGGER.info("Index {} already holds a newer version of report {} than {}.",
                        operation.target().indexName(), operation.reportId(), operation.version());
            }
            deadLetters.resolveIndexFailure(operation);
            return true;
        } catch (PermanentIndexingException rejected) {
            deadLetters.storeIndexFailure(operation);
            LOGGER.error("Index {} rejected report {} v{}; quarantined.", operation.target().indexName(),
                    operation.reportId(), operation.version());
            return false;
        }
    }
}
