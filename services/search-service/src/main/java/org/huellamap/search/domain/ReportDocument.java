package org.huellamap.search.domain;

import java.time.Instant;
import java.util.List;
import java.util.Objects;
import java.util.UUID;

/**
 * Public read model of a report. It intentionally has no publisher, actor, object key or exact
 * coordinate: whatever the incoming event carries, only these fields can reach the index.
 */
public record ReportDocument(
        UUID id,
        ReportType type,
        Species species,
        Sex sex,
        String size,
        String ageRange,
        String breed,
        List<String> colors,
        String description,
        GeoLocation location,
        String locality,
        ReportStatus status,
        Instant validUntil,
        Instant createdAt,
        Instant updatedAt,
        List<PublicImage> images) {

    public static final int MAX_DESCRIPTION_LENGTH = 2000;
    public static final int MAX_SHORT_TEXT_LENGTH = 80;
    public static final int MAX_LOCALITY_LENGTH = 100;
    public static final int MAX_COLORS = 5;

    public ReportDocument {
        Objects.requireNonNull(id, "id");
        Objects.requireNonNull(type, "type");
        Objects.requireNonNull(species, "species");
        Objects.requireNonNull(sex, "sex");
        Objects.requireNonNull(status, "status");
        Objects.requireNonNull(validUntil, "validUntil");
        Objects.requireNonNull(createdAt, "createdAt");
        Objects.requireNonNull(updatedAt, "updatedAt");
        size = requireText(size, "size", MAX_SHORT_TEXT_LENGTH);
        ageRange = requireText(ageRange, "ageRange", MAX_SHORT_TEXT_LENGTH);
        description = requireText(description, "description", MAX_DESCRIPTION_LENGTH);
        breed = optionalText(breed, "breed", MAX_SHORT_TEXT_LENGTH);
        locality = optionalText(locality, "locality", MAX_LOCALITY_LENGTH);
        colors = List.copyOf(Objects.requireNonNull(colors, "colors"));
        if (colors.isEmpty() || colors.size() > MAX_COLORS) {
            throw new IllegalArgumentException("A report has between 1 and 5 colors.");
        }
        colors.forEach(color -> requireText(color, "color", 32));
        location = location == null ? null : location.approximate();
        images = images == null ? List.of() : List.copyOf(images);
    }

    /**
     * SHA-256 of an explicit canonical form of every indexed field. Two events with the same
     * aggregate version must carry the same fingerprint; otherwise the producer broke the
     * version contract and the event is a conflict, not a duplicate.
     */
    public String fingerprint() {
        StringBuilder canonical = new StringBuilder();
        for (Object value : List.of(id, type, species, sex, size, ageRange, nullable(breed), colors,
                description, location == null ? "-" : location.latitude() + "," + location.longitude(),
                nullable(locality), status, validUntil, createdAt, updatedAt)) {
            canonical.append(value).append('\u001f');
        }
        images.forEach(image -> canonical.append(image.id()).append(':').append(image.contentType()).append('\u001e'));
        return Fingerprints.sha256(canonical.toString());
    }

    private static Object nullable(Object value) {
        return value == null ? "-" : value;
    }

    /** Reports only lists a report while it is published and not expired; Search applies the same rule. */
    public boolean isPubliclyVisibleAt(Instant now) {
        return status == ReportStatus.PUBLISHED && validUntil.isAfter(now);
    }

    public record PublicImage(UUID id, String contentType) {
        public PublicImage {
            Objects.requireNonNull(id, "image id");
            if (!List.of("image/jpeg", "image/png", "image/webp").contains(contentType)) {
                throw new IllegalArgumentException("Unsupported image content type.");
            }
        }
    }

    private static String requireText(String value, String field, int maxLength) {
        String text = optionalText(value, field, maxLength);
        if (text == null) {
            throw new IllegalArgumentException(field + " is required.");
        }
        return text;
    }

    private static String optionalText(String value, String field, int maxLength) {
        if (value == null || value.isBlank()) {
            return null;
        }
        String text = value.strip();
        if (text.length() > maxLength) {
            throw new IllegalArgumentException(field + " exceeds " + maxLength + " characters.");
        }
        return text;
    }
}
