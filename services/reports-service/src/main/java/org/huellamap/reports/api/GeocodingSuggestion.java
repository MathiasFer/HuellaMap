package org.huellamap.reports.api;

public record GeocodingSuggestion(
        String label,
        double latitude,
        double longitude,
        String type) {
}
