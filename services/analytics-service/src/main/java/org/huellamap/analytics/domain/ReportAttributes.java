package org.huellamap.analytics.domain;

import java.time.Instant;
import java.util.Objects;

/**
 * The classification of a report that indicators group by. Nothing here identifies a person: no
 * publisher, description, breed, colors, coordinates or free text other than the locality name,
 * which Reports already shows publicly.
 *
 * <p>{@code sex}, {@code size}, {@code age}, {@code locality} and {@code validUntil} are null when
 * the event did not carry them (payload schema 1) or the report left them blank.
 */
public record ReportAttributes(
        ReportType type,
        Species species,
        Sex sex,
        SizeCategory size,
        AgeCategory age,
        String locality,
        Instant createdAt,
        Instant validUntil,
        DataLevel level) {

    public ReportAttributes {
        Objects.requireNonNull(type, "type");
        Objects.requireNonNull(species, "species");
        Objects.requireNonNull(createdAt, "createdAt");
        Objects.requireNonNull(level, "level");
        locality = TextFolding.clean(locality);
        if (locality != null && locality.length() > 100) {
            throw new IllegalArgumentException("locality is longer than 100 characters.");
        }
    }

    /** Schema 1 events only carry type, species and creation time. */
    public static ReportAttributes minimal(ReportType type, Species species, Instant createdAt) {
        return new ReportAttributes(type, species, null, null, null, null, createdAt, null, DataLevel.MINIMAL);
    }

    /** Grouping key: localities are compared case and accent insensitively. */
    public String localityKey() {
        return TextFolding.fold(locality);
    }

    /** Content identity at one version, used to tell a redelivered change from a conflicting one. */
    public String fingerprint() {
        return String.join("|", type.name(), species.name(), name(sex), name(size), name(age),
                Objects.toString(localityKey(), ""), createdAt.toString(), Objects.toString(validUntil, ""),
                level.name());
    }

    private static String name(Enum<?> value) {
        return value == null ? "" : value.name();
    }
}
