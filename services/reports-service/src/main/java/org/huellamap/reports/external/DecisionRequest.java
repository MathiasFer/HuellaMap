package org.huellamap.reports.external;

import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Sex;
import org.huellamap.reports.domain.Species;

import java.util.List;
import java.util.UUID;

/**
 * @param revision the one that the administrator read. If another arrived later, the decision is refused
 * @param reportId the report that receives the source or the link
 * @param changes  corrections before publishing; what is missing is taken from the post
 */
public record DecisionRequest(@NotNull Action action, @Min(1) int revision, UUID reportId, @Valid Changes changes,
                              @NotBlank @Size(max = 1000) String note) {

    public enum Action {
        PUBLISH,
        /** The post repeats a report: its source is added there. */
        ADD_SOURCE,
        /** Links a published post with another case, without merging them. */
        LINK,
        REJECT,
        /** The original disappeared or its author asked for it. */
        WITHDRAW,
        /** A published post was reviewed again and nothing changes. */
        KEEP
    }

    public record Changes(ReportType type, Species species, Sex sex, @Size(min = 1, max = 80) String size,
                          @Size(min = 1, max = 80) String ageRange,
                          @Size(min = 1, max = 5) List<@NotBlank @Size(max = 32) String> colors,
                          @Size(min = 1, max = 2000) String description, @Size(max = 100) String locality,
                          @DecimalMin("-90.0") @DecimalMax("90.0") Double latitude,
                          @DecimalMin("-180.0") @DecimalMax("180.0") Double longitude) {
        static final Changes NONE = new Changes(null, null, null, null, null, null, null, null, null, null);
    }
}
