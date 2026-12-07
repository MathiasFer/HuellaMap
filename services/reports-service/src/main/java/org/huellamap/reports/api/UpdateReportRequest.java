package org.huellamap.reports.api;

import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Future;
import jakarta.validation.constraints.Size;
import org.huellamap.reports.domain.Sex;
import org.huellamap.reports.domain.Species;

import java.time.Instant;
import java.util.List;

public record UpdateReportRequest(
        @Size(max = 80) String size,
        @Size(max = 80) String ageRange,
        @Size(max = 80) String breed,
        Sex sex,
        Species species,
        @Size(min = 1, max = 5) List<@Size(max = 32) String> colors,
        @Size(max = 2000) String description,
        @DecimalMin("-90.0") @DecimalMax("90.0") Double latitude,
        @DecimalMin("-180.0") @DecimalMax("180.0") Double longitude,
        @DecimalMin("0.0") @DecimalMax("100000.0") Double locationAccuracyMeters,
        @Future Instant validUntil,
        @Size(max = 100) String locality,
        Boolean clearCoordinates) {

    public boolean isEmpty() {
        return size == null && ageRange == null && breed == null && sex == null && species == null && colors == null
                && description == null && latitude == null && longitude == null
                && locationAccuracyMeters == null && validUntil == null && locality == null
                && clearCoordinates == null;
    }
}
