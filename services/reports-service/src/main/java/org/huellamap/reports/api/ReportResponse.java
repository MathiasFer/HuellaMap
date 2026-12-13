package org.huellamap.reports.api;

import com.fasterxml.jackson.annotation.JsonInclude;
import org.huellamap.reports.domain.ClosureReason;
import org.huellamap.reports.domain.ReportStatus;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Sex;
import org.huellamap.reports.domain.Species;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

@JsonInclude(JsonInclude.Include.NON_NULL)
public record ReportResponse(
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
        Double locationAccuracyMeters,
        String locality,
        ReportStatus status,
        ClosureReason closureReason,
        Instant validUntil,
        Instant createdAt,
        Instant updatedAt,
        UUID publisherId,
        List<ReportImageResponse> images) {
}
