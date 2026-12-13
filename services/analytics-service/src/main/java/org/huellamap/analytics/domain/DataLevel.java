package org.huellamap.analytics.domain;

/** How much of a report's attributes the events delivered: the origin of a fact. */
public enum DataLevel {
    /** Payload schema 1: type, species and creation time only. */
    MINIMAL,
    /** Payload schema 2: the public report snapshot. */
    FULL
}
