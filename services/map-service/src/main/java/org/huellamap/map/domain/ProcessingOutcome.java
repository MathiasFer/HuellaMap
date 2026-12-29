package org.huellamap.map.domain;

public enum ProcessingOutcome {
    /** The projection changed. */
    APPLIED,
    /** The same report version (or an already applied removal): nothing changed. */
    DUPLICATE,
    /** An older report version than the one projected: ignored. */
    STALE,
    /** An update that cannot be ordered against a legacy, unversioned closure: ignored. */
    UNORDERED,
    /** The event carries nothing the map can use. */
    SKIPPED
}
