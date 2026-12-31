package org.huellamap.map.domain;

import java.time.Instant;
import java.util.Objects;

/**
 * What the map keeps about a published report. Description, photos, breed, publisher and any other
 * attribute are deliberately absent: the map links to the report instead.
 *
 * @param point null when the report has no public location; it is then never drawn
 */
public record MapReport(ReportType type, Species species, String locality, Instant publishedAt, Instant validUntil,
                        GeoPoint point) {
    public MapReport {
        Objects.requireNonNull(type, "type");
        Objects.requireNonNull(species, "species");
        Objects.requireNonNull(publishedAt, "publishedAt");
        Objects.requireNonNull(validUntil, "validUntil");
        locality = locality == null || locality.isBlank() ? null : locality.strip();
    }
}
