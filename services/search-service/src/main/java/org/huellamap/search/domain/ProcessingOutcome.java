package org.huellamap.search.domain;

/** Result of handling one event, recorded in the persistent inbox. */
public enum ProcessingOutcome {
    /** The change was accepted and queued for the index. */
    APPLIED,
    /** The same event id was already handled for this projection. */
    DUPLICATE,
    /** Another event already applied this exact version with identical content. */
    UNCHANGED,
    /** A newer version of the report was already applied. */
    STALE,
    /** Same version as the applied one but different content: the producer broke the version contract. */
    CONFLICT,
    /** A versioned change after a legacy removal without version; kept out of the index. */
    UNORDERED,
    /** A valid event that carries nothing the projection can use. */
    SKIPPED;

    /** Outcomes that point at a contract problem and are also quarantined for an operator. */
    public boolean needsAttention() {
        return this == CONFLICT || this == UNORDERED;
    }
}
