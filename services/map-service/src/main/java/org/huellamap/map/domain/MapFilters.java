package org.huellamap.map.domain;

import java.time.LocalDate;
import java.util.Set;

/**
 * Filters over the reports that are active now. The dates select by publication day; they never
 * bring back reports that were active then and are closed or expired today.
 */
public record MapFilters(Set<ReportType> types, Set<Species> species, LocalDate publishedFrom, LocalDate publishedTo,
                         Set<String> sources) {
    public MapFilters {
        types = Set.copyOf(types);
        species = Set.copyOf(species);
        sources = Set.copyOf(sources);
        if (publishedFrom != null && publishedTo != null && publishedFrom.isAfter(publishedTo)) {
            throw new InvalidMapQueryException(InvalidMapQueryException.Reason.DATE_ORDER);
        }
    }
}
