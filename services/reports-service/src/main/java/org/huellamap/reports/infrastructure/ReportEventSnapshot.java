package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.annotation.JsonInclude;
import org.huellamap.reports.api.ReportResponse;
import org.huellamap.reports.domain.ReportStatus;

import java.util.List;
import java.util.UUID;

import static org.huellamap.reports.domain.ReportLocation.approximateCoordinate;

/** Explicit public projection, never the API or database representation. */
@JsonInclude(JsonInclude.Include.NON_NULL)
record ReportEventSnapshot(UUID id, String type, String species, String sex, String size, String ageRange,
                           String breed, List<String> colors, String description, Double latitude,
                           Double longitude, String locality, String status, String validUntil,
                           String createdAt, String updatedAt, String closedAt, String closureReason,
                           List<PublicImage> images) {
    static ReportEventSnapshot from(ReportResponse report) {
        boolean published = report.status() == ReportStatus.PUBLISHED;
        return new ReportEventSnapshot(report.id(), report.type().name(), report.species().name(),
                report.sex().name(), report.size(), report.ageRange(), report.breed(), report.colors(),
                published ? report.description() : null,
                published && report.latitude() != null ? approximateCoordinate(report.latitude()) : null,
                published && report.longitude() != null ? approximateCoordinate(report.longitude()) : null,
                report.locality(), report.status().name(), report.validUntil().toString(),
                report.createdAt().toString(), report.updatedAt().toString(),
                published ? null : report.updatedAt().toString(),
                published ? null : report.closureReason().name(),
                published ? report.images().stream().filter(image -> image.publicDisplay())
                        .map(image -> new PublicImage(image.id(), image.contentType(), true)).toList() : List.of());
    }

    record PublicImage(UUID id, String contentType, boolean publicDisplay) {}
}
