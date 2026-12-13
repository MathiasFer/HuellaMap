package org.huellamap.search.application.port.in;

import org.huellamap.search.domain.SearchCriteria;
import org.huellamap.search.domain.SearchResult;

/** Query side of Search: public report search. */
public interface SearchReportsUseCase {
    SearchResult search(SearchCriteria criteria);
}
