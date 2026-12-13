package org.huellamap.reports.application;

import org.huellamap.reports.api.GeocodingSuggestion;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import java.util.function.Supplier;

@Service
public class GeocodingService {
    private static final int MAX_LIMIT = 10;
    private static final int MIN_QUERY_LENGTH = 2;
    private static final int MAX_QUERY_LENGTH = 120;

    private final GeocodingProvider provider;
    private final boolean enabled;
    private final long cacheTtlMillis;
    private final int maxResults;
    private final Map<String, CacheEntry> cache = new ConcurrentHashMap<>();

    public GeocodingService(
            GeocodingProvider provider,
            @Value("${huellamap.geocoding.enabled:true}") boolean enabled,
            @Value("${huellamap.geocoding.cache-ttl-seconds:300}") long cacheTtlSeconds,
            @Value("${huellamap.geocoding.max-results:5}") int maxResults) {
        this.provider = provider;
        this.enabled = enabled;
        this.cacheTtlMillis = Math.max(0, cacheTtlSeconds) * 1000;
        this.maxResults = Math.max(1, Math.min(maxResults, MAX_LIMIT));
    }

    public List<GeocodingSuggestion> search(String rawQuery, int limit) {
        requireEnabled();
        String query = rawQuery == null ? "" : rawQuery.trim();
        if (query.length() < MIN_QUERY_LENGTH || query.length() > MAX_QUERY_LENGTH) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "The address query must contain between 2 and 120 characters.");
        }
        int effectiveLimit = Math.max(1, Math.min(Math.min(limit, MAX_LIMIT), maxResults));
        String key = "search:" + query.toLowerCase(Locale.ROOT) + ":" + effectiveLimit;
        @SuppressWarnings("unchecked")
        List<GeocodingSuggestion> suggestions = (List<GeocodingSuggestion>) cached(
                key, () -> provider.search(query, effectiveLimit));
        return suggestions;
    }

    public Optional<GeocodingSuggestion> reverse(double latitude, double longitude) {
        requireEnabled();
        if (!Double.isFinite(latitude) || !Double.isFinite(longitude)
                || latitude < -90 || latitude > 90
                || longitude < -180 || longitude > 180) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "Reverse geocoding coordinates are outside valid latitude/longitude ranges.");
        }
        String key = "reverse:" + round(latitude) + ":" + round(longitude);
        @SuppressWarnings("unchecked")
        Optional<GeocodingSuggestion> suggestion = (Optional<GeocodingSuggestion>) cached(
                key, () -> provider.reverse(latitude, longitude));
        return suggestion;
    }

    private Object cached(String key, Supplier<?> loader) {
        long now = System.currentTimeMillis();
        CacheEntry entry = cache.get(key);
        if (entry != null && entry.expiresAtMillis() > now) {
            return entry.value();
        }
        Object value = loader.get();
        if (cacheTtlMillis > 0) {
            cache.put(key, new CacheEntry(value, now + cacheTtlMillis));
            if (cache.size() > 2_000) {
                cache.entrySet().removeIf(candidate -> candidate.getValue().expiresAtMillis() <= now);
            }
        }
        return value;
    }

    private void requireEnabled() {
        if (!enabled) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE,
                    "Address search is not configured.");
        }
    }

    private static String round(double value) {
        return String.format(Locale.ROOT, "%.4f", value);
    }

    private record CacheEntry(Object value, long expiresAtMillis) {
    }
}
