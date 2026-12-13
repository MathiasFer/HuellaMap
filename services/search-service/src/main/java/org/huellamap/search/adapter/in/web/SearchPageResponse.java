package org.huellamap.search.adapter.in.web;

import io.swagger.v3.oas.annotations.media.Schema;
import org.huellamap.search.domain.SearchCriteria;
import org.huellamap.search.domain.SearchResult;

import java.util.List;

@Schema(name = "SearchPage", description = "One page of search results.")
public record SearchPageResponse(
        List<ReportSearchItem> items,
        @Schema(description = "Zero-based page number.") int page,
        int size,
        long totalElements,
        int totalPages,
        SearchCriteria.SortOrder sort) {

    static SearchPageResponse from(SearchResult result, SearchCriteria.SortOrder sort) {
        return new SearchPageResponse(
                result.items().stream().map(ReportSearchItem::from).toList(),
                result.page().number(),
                result.page().size(),
                result.totalElements(),
                result.totalPages(),
                sort);
    }
}
