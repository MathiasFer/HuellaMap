package org.huellamap.analytics.support;

/** A Kafka record as Reports would publish it: key = aggregateId, value = envelope JSON. */
public record FixtureEvent(String key, String json) {
}
