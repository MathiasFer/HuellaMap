package org.huellamap.analytics.application.port.out;

import org.huellamap.analytics.application.SourcePosition;

/**
 * First and last offset projected per partition. A projection whose first offset on every
 * partition is 0 has seen the whole log; otherwise part of the history was never projected.
 */
public interface SourceCoverage {
    void advance(SourcePosition position);
}
