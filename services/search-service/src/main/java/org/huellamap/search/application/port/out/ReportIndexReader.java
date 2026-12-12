package org.huellamap.search.application.port.out;

import org.huellamap.search.domain.SearchCriteria;
import org.huellamap.search.domain.SearchResult;

import java.time.Instant;

/** Reads the public projection; must only return reports visible at {@code now}. */
public interface ReportIndexReader {
    SearchResult search(SearchCriteria criteria, Instant now);
}
