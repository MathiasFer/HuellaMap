package org.huellamap.map.support;

/** A Kafka record to publish: its key (the report id) and its JSON value. */
public record FixtureEvent(String key, String json) {
}
