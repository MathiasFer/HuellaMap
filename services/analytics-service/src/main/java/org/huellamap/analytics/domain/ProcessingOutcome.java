package org.huellamap.analytics.domain;

/** What processing an event did to the projection. */
public enum ProcessingOutcome {
    /** The event changed the projection. */
    APPLIED,
    /** The same eventId was already processed (redelivery). */
    DUPLICATE,
    /** A different eventId describing exactly the state already held. */
    UNCHANGED,
    /** Older than the state already held; ignored. */
    STALE,
    /** Same version as the state held but different content; quarantined, nothing changed. */
    CONFLICT,
    /** Carries nothing Analytics uses (schema 1 updates, unknown event types). */
    SKIPPED
}
