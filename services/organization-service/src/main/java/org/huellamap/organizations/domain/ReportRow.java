package org.huellamap.organizations.domain;

import java.time.Instant;
import java.util.List;

/** One valid row, with the same fields and limits as a report created in the web. */
public record ReportRow(Type type, Species species, Sex sex, String size, String ageRange, String breed,
                        List<String> colors, String description, String locality, Double latitude, Double longitude,
                        Double locationAccuracyMeters, Instant validUntil) {

    public enum Type {LOST, SIGHTED, FOUND, ADOPTION}

    public enum Species {DOG, CAT, OTHER}

    public enum Sex {MALE, FEMALE, UNKNOWN}
}
