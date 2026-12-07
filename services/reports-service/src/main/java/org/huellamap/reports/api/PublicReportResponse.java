package org.huellamap.reports.api;

import com.fasterxml.jackson.annotation.JsonInclude;
import org.huellamap.reports.domain.ReportStatus;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Sex;
import org.huellamap.reports.domain.Species;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

import static org.huellamap.reports.domain.ReportLocation.approximateCoordinate;

@JsonInclude(JsonInclude.Include.NON_NULL)
public record PublicReportResponse(
        UUID id, ReportType type, Species species, Sex sex, String size, String ageRange, String breed,
        List<String> colors, String description, Double latitude, Double longitude, String locality,
        ReportStatus status, Instant validUntil, Instant createdAt, Instant updatedAt,
        List<PublicImage> images) {

    public static PublicReportResponse from(ReportResponse report) {
        return new PublicReportResponse(report.id(), report.type(), report.species(), report.sex(),
                report.size(), report.ageRange(), report.breed(), report.colors(), report.description(),
                approximateCoordinate(report.latitude()), approximateCoordinate(report.longitude()), report.locality(),
                report.status(), report.validUntil(), report.createdAt(), report.updatedAt(),
                report.images().stream().filter(ReportImageResponse::publicDisplay)
                        .map(image -> new PublicImage(image.id(), image.contentType())).toList());
    }

    public record PublicImage(UUID id, String contentType) {}
}
