package org.huellamap.analytics.application;

/**
 * Size and SHA-256 of a Kafka record's value: what is kept instead of the value itself, so that a
 * repair can prove it reads back exactly the record that was rejected.
 */
public record RecordFingerprint(Integer bytes, String sha256) {
    public static final RecordFingerprint NONE = new RecordFingerprint(null, null);

    public boolean verifiable() {
        return sha256 != null;
    }
}
