package org.huellamap.search.domain;

import java.util.List;

/** One page of matching public reports. */
public record SearchResult(List<Hit> items, long totalElements, SearchCriteria.PageRequest page) {

    public SearchResult {
        items = List.copyOf(items);
    }

    public int totalPages() {
        return (int) Math.ceil((double) totalElements / page.size());
    }

    /** @param distanceMeters distance from the requested centre, when one was given */
    public record Hit(ReportDocument report, Double distanceMeters) {
    }
}
