package org.huellamap.search.adapter.in.web;

import com.fasterxml.jackson.annotation.JsonInclude;
import io.swagger.v3.oas.annotations.media.Schema;
import org.huellamap.search.domain.ReportDocument;
import org.huellamap.search.domain.ReportStatus;
import org.huellamap.search.domain.ReportType;
import org.huellamap.search.domain.SearchResult;
import org.huellamap.search.domain.Sex;
import org.huellamap.search.domain.Species;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** Public search hit. Field names match the Reports public listing so clients can share models. */
@JsonInclude(JsonInclude.Include.NON_NULL)
@Schema(name = "ReportSearchItem", description = "A published report. Coordinates are approximated to three decimals.")
public record ReportSearchItem(
        UUID id,
        ReportType type,
        Species species,
        Sex sex,
        String size,
        String ageRange,
        String breed,
        List<String> colors,
        String description,
        Double latitude,
        Double longitude,
        String locality,
        ReportStatus status,
        Instant validUntil,
        Instant createdAt,
        Instant updatedAt,
        @Schema(description = "Images the owner approved for public display. Fetch them through the Reports public image URL endpoint.")
        List<Image> images,
        @Schema(description = "Distance in metres from the requested centre, when nearLatitude/nearLongitude were given.")
        Double distanceMeters) {

    static ReportSearchItem from(SearchResult.Hit hit) {
        ReportDocument report = hit.report();
        return new ReportSearchItem(
                report.id(), report.type(), report.species(), report.sex(), report.size(), report.ageRange(),
                report.breed(), report.colors(), report.description(),
                report.location() == null ? null : report.location().latitude(),
                report.location() == null ? null : report.location().longitude(),
                report.locality(), report.status(), report.validUntil(), report.createdAt(), report.updatedAt(),
                report.images().stream().map(image -> new Image(image.id(), image.contentType())).toList(),
                hit.distanceMeters());
    }

    public record Image(UUID id, String contentType) {
    }
}
