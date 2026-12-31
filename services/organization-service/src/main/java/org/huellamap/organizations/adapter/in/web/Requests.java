package org.huellamap.organizations.adapter.in.web;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import org.huellamap.organizations.adapter.out.persistence.JobStore.Filters;
import org.huellamap.organizations.domain.Organization.Kind;
import org.huellamap.organizations.domain.Organization.Profile;
import org.huellamap.organizations.domain.Organization.Role;
import org.huellamap.organizations.domain.OrganizationStatus;
import org.huellamap.organizations.domain.ReportRow.Species;
import org.huellamap.organizations.domain.ReportRow.Type;

import java.time.LocalDate;
import java.util.List;
import java.util.Set;

final class Requests {
    private Requests() {
    }

    record ProfileRequest(@NotBlank @Size(max = 120) String name, @NotNull Kind kind,
                          @NotBlank @Size(max = 100) String locality,
                          @Size(max = 200) @Pattern(regexp = "https?://[^\\s<>\"]+") String website,
                          @Size(max = 1000) String about) {
        Profile profile() {
            return new Profile(name.strip(), kind, locality.strip(), website, about);
        }
    }

    record DecisionRequest(@NotNull OrganizationStatus status, @Size(max = 500) String reason) {
    }

    record AcceptRequest(@NotBlank @Size(max = 100) String code) {
    }

    record RoleRequest(@NotNull Role role) {
    }

    record WebhookRequest(@NotBlank @Size(max = 500) String url) {
    }

    /** The day filters are days of Ecuador, both included. */
    record ExportRequest(Set<@NotNull Type> types, Set<@NotNull Species> species,
                         @Size(max = 100) String locality, LocalDate publishedFrom, LocalDate publishedTo) {
        Filters filters() {
            return new Filters(names(types), names(species), locality == null || locality.isBlank() ? null : locality.strip(),
                    publishedFrom, publishedTo);
        }

        private static List<String> names(Set<? extends Enum<?>> values) {
            return values == null ? List.of() : values.stream().map(Enum::name).sorted().toList();
        }
    }
}
