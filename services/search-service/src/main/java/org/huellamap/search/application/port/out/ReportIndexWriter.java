package org.huellamap.search.application.port.out;

import org.huellamap.search.application.IndexOperation;
import org.huellamap.search.application.PermanentIndexingException;

/**
 * Writes public documents. Every write, deletes included, carries the operation's external
 * version: replaying the same version is a no-op and an older one never replaces or deletes a
 * newer document. There is no unversioned fallback.
 */
public interface ReportIndexWriter {

    /**
     * @return {@link Result#SUPERSEDED} when the index already holds a newer version
     * @throws PermanentIndexingException when the index rejects the document for good
     */
    Result apply(IndexOperation operation);

    enum Result {
        WRITTEN,
        SUPERSEDED
    }
}
