package org.huellamap.search.adapter.out.elasticsearch;

import org.huellamap.search.domain.GeoLocation;
import org.huellamap.search.domain.ReportDocument;
import org.huellamap.search.domain.ReportStatus;
import org.huellamap.search.domain.ReportType;
import org.huellamap.search.domain.Sex;
import org.huellamap.search.domain.Species;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** Exact {@code _source} shape stored in Elasticsearch; must stay in step with reports-index.json. */
public record IndexedReport(
        String id,
        String type,
        String species,
        String sex,
        String status,
        String size,
        String ageRange,
        String breed,
        List<String> colors,
        String description,
        String locality,
        Point location,
        Instant validUntil,
        Instant createdAt,
        Instant updatedAt,
        List<Image> images,
        Long aggregateVersion) {

    public static IndexedReport from(ReportDocument document, Long version) {
        GeoLocation location = document.location();
        return new IndexedReport(
                document.id().toString(),
                document.type().name(),
                document.species().name(),
                document.sex().name(),
                document.status().name(),
                document.size(),
                document.ageRange(),
                document.breed(),
                document.colors(),
                document.description(),
                document.locality(),
                location == null ? null : new Point(location.latitude(), location.longitude()),
                document.validUntil(),
                document.createdAt(),
                document.updatedAt(),
                document.images().stream().map(image -> new Image(image.id().toString(), image.contentType())).toList(),
                version);
    }

    public ReportDocument toDocument() {
        return new ReportDocument(
                UUID.fromString(id),
                ReportType.valueOf(type),
                Species.valueOf(species),
                Sex.valueOf(sex),
                size,
                ageRange,
                breed,
                colors,
                description,
                location == null ? null : new GeoLocation(location.lat(), location.lon()),
                locality,
                ReportStatus.valueOf(status),
                validUntil,
                createdAt,
                updatedAt,
                images == null ? List.of() : images.stream()
                        .map(image -> new ReportDocument.PublicImage(UUID.fromString(image.id()), image.contentType()))
                        .toList());
    }

    public record Point(double lat, double lon) {
    }

    public record Image(String id, String contentType) {
    }
}
