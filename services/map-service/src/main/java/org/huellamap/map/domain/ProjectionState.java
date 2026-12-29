package org.huellamap.map.domain;

/**
 * What is already known about a report.
 *
 * @param version          last applied version, null if none
 * @param removed          closed, withdrawn or expired
 * @param unorderedRemoval removed by a schema 1 closure, whose version is unknown
 */
public record ProjectionState(Long version, boolean removed, boolean unorderedRemoval) {
    public static final ProjectionState UNKNOWN = new ProjectionState(null, false, false);
}
