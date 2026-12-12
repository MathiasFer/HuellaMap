package org.huellamap.analytics.adapter.in.kafka;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.analytics.application.RecordFingerprint;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.UUID;

/**
 * What is kept of a record instead of its body: size, SHA-256 and, only when they are well-formed
 * UUIDs, its key and eventId. Nothing else of a message is ever stored or logged.
 */
public final class Payloads {
    private Payloads() {
    }

    public static RecordFingerprint fingerprint(String payload) {
        return payload == null ? RecordFingerprint.NONE
                : new RecordFingerprint(payload.getBytes(StandardCharsets.UTF_8).length, sha256(payload));
    }

    public static String sha256(String payload) {
        if (payload == null) {
            return null;
        }
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(payload.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException exception) {
            throw new IllegalStateException(exception);
        }
    }

    /** The value as a UUID, or null: arbitrary text is never kept. */
    public static UUID uuid(Object value) {
        if (value == null) {
            return null;
        }
        try {
            String text = value.toString();
            UUID uuid = UUID.fromString(text);
            // UUID.fromString accepts non-canonical forms such as "1-1-1-1-1".
            return uuid.toString().equalsIgnoreCase(text) ? uuid : null;
        } catch (IllegalArgumentException notUuid) {
            return null;
        }
    }

    /** The envelope's eventId if the payload is JSON and it is a canonical UUID. */
    public static UUID eventId(ObjectMapper objectMapper, String payload) {
        if (payload == null) {
            return null;
        }
        try {
            JsonNode node = objectMapper.readTree(payload).path("eventId");
            return node.isTextual() ? uuid(node.asText()) : null;
        } catch (Exception notAvailable) {
            return null;
        }
    }
}
