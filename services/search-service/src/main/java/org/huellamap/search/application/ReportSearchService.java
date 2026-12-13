package org.huellamap.search.application;

import org.huellamap.search.application.port.in.SearchReportsUseCase;
import org.huellamap.search.application.port.out.ReportIndexReader;
import org.huellamap.search.domain.SearchCriteria;
import org.huellamap.search.domain.SearchResult;

import java.time.Clock;

/** Answers searches from the projection only; it never calls Reports. */
public class ReportSearchService implements SearchReportsUseCase {
    private final ReportIndexReader index;
    private final Clock clock;

    public ReportSearchService(ReportIndexReader index, Clock clock) {
        this.index = index;
        this.clock = clock;
    }

    @Override
    public SearchResult search(SearchCriteria criteria) {
        return index.search(criteria, clock.instant());
    }
}
