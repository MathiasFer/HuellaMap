package org.huellamap.reports.api;

import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Future;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Sex;
import org.huellamap.reports.domain.Species;

import java.time.Instant;
import java.util.List;

public record CreateReportRequest(
        @NotNull ReportType type,
        @NotNull Species species,
        @NotNull Sex sex,
        @NotBlank @Size(max = 80) String size,
        @NotBlank @Size(max = 80) String ageRange,
        @Size(max = 80) String breed,
        @NotNull @Size(min = 1, max = 5) List<@NotBlank @Size(max = 32) String> colors,
        @NotBlank @Size(max = 2000) String description,
        @DecimalMin("-90.0") @DecimalMax("90.0") Double latitude,
        @DecimalMin("-180.0") @DecimalMax("180.0") Double longitude,
        @DecimalMin("0.0") @DecimalMax("100000.0") Double locationAccuracyMeters,
        @Future Instant validUntil,
        @Size(max = 100) String locality,
        boolean publishImage) {
}
