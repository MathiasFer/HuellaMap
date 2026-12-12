package org.huellamap.analytics.domain.indicator;

/**
 * Attributes a distribution can group the cohort by. Values that the events did not provide fall
 * in the {@link #UNKNOWN} bucket instead of being dropped, so buckets always add up to the cohort.
 */
public enum Dimension {
    TYPE, SPECIES, SEX, SIZE, AGE, LOCALITY,
    /** ACTIVE, EXPIRED_WITHOUT_CLOSURE, VALIDITY_UNKNOWN or CLOSED. */
    STATUS,
    /** Closed reports only: REUNITED, ADOPTED, EXPIRED or UNKNOWN. */
    CLOSURE_REASON;

    public static final String UNKNOWN = "UNKNOWN";
    /** Localities with fewer reports than the minimum group size are merged into this bucket. */
    public static final String OTHER_LOCALITIES = "OTHER_LOCALITIES";
}
