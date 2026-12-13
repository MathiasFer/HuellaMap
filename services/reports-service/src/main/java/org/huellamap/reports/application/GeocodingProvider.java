package org.huellamap.reports.application;

import org.huellamap.reports.api.GeocodingSuggestion;

import java.util.List;
import java.util.Optional;

public interface GeocodingProvider {
    List<GeocodingSuggestion> search(String query, int limit);

    Optional<GeocodingSuggestion> reverse(double latitude, double longitude);
}
