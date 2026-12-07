package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;
import org.huellamap.reports.api.GeocodingSuggestion;
import org.huellamap.reports.application.GeocodingProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.server.ResponseStatusException;

import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Optional;

@Component
public class PhotonGeocodingProvider implements GeocodingProvider {
    private static final double ECUADOR_LATITUDE = -1.8312;
    private static final double ECUADOR_LONGITUDE = -78.1834;

    private final RestClient http;
    private final String apiKey;
    private final String userAgent;

    @Autowired
    public PhotonGeocodingProvider(
            RestClient.Builder builder,
            @Value("${huellamap.geocoding.base-url:https://photon.komoot.io}") String baseUrl,
            @Value("${huellamap.geocoding.api-key:}") String apiKey,
            @Value("${huellamap.geocoding.user-agent:HuellaMap/1.0 (+https://huellamap.local)}") String userAgent,
            @Value("${huellamap.geocoding.timeout-ms:4000}") int timeoutMs) {
        this(builder.baseUrl(baseUrl).requestFactory(requestFactory(timeoutMs)).build(), apiKey, userAgent);
    }

    PhotonGeocodingProvider(RestClient http, String apiKey, String userAgent) {
        this.http = http;
        this.apiKey = apiKey == null ? "" : apiKey.trim();
        this.userAgent = userAgent;
    }

    @Override
    public List<GeocodingSuggestion> search(String query, int limit) {
        PhotonResponse response = get(builder -> builder
                .path("/api")
                .queryParam("q", query)
                .queryParam("limit", limit)
                .queryParam("lat", ECUADOR_LATITUDE)
                .queryParam("lon", ECUADOR_LONGITUDE)
                .build());
        return suggestions(response);
    }

    @Override
    public Optional<GeocodingSuggestion> reverse(double latitude, double longitude) {
        PhotonResponse response = get(builder -> builder
                .path("/reverse")
                .queryParam("lat", latitude)
                .queryParam("lon", longitude)
                .queryParam("limit", 1)
                .build());
        return suggestions(response).stream().findFirst();
    }

    private PhotonResponse get(java.util.function.Function<org.springframework.web.util.UriBuilder,
            java.net.URI> uri) {
        try {
            RestClient.RequestHeadersSpec<?> request = http.get().uri(uri)
                    .accept(org.springframework.http.MediaType.APPLICATION_JSON)
                    .header(HttpHeaders.USER_AGENT, userAgent);
            if (!apiKey.isBlank()) {
                request = request.header("X-Api-Key", apiKey);
            }
            return request.retrieve().body(PhotonResponse.class);
        } catch (RestClientException exception) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE,
                    "The address search provider is temporarily unavailable.");
        }
    }

    private static List<GeocodingSuggestion> suggestions(PhotonResponse response) {
        if (response == null || response.features() == null) {
            return List.of();
        }
        List<GeocodingSuggestion> results = new ArrayList<>();
        for (Feature feature : response.features()) {
            if (feature == null || feature.geometry() == null || feature.properties() == null) {
                continue;
            }
            List<Double> coordinates = feature.geometry().coordinates();
            if (coordinates == null || coordinates.size() < 2) {
                continue;
            }
            Double longitude = coordinates.get(0);
            Double latitude = coordinates.get(1);
            if (longitude == null || latitude == null
                    || !Double.isFinite(latitude) || !Double.isFinite(longitude)
                    || latitude < -90 || latitude > 90
                    || longitude < -180 || longitude > 180) {
                continue;
            }
            String label = label(feature.properties());
            if (label.isBlank()) {
                continue;
            }
            results.add(new GeocodingSuggestion(label, latitude, longitude, type(feature.properties())));
        }
        return List.copyOf(results);
    }

    private static String label(PhotonProperties properties) {
        LinkedHashSet<String> parts = new LinkedHashSet<>();
        add(parts, properties.name());
        String street = join(properties.street(), properties.housenumber());
        if (street != null && !street.equalsIgnoreCase(properties.name())) {
            add(parts, street);
        }
        add(parts, join(properties.postcode(), properties.city()));
        add(parts, properties.district());
        add(parts, properties.state());
        add(parts, properties.country());
        return String.join(", ", parts);
    }

    private static String type(PhotonProperties properties) {
        if (properties.type() != null && !properties.type().isBlank()) {
            return properties.type();
        }
        return properties.osmValue();
    }

    private static String join(String first, String second) {
        String left = first == null ? "" : first.trim();
        String right = second == null ? "" : second.trim();
        if (left.isEmpty()) return right.isEmpty() ? null : right;
        if (right.isEmpty()) return left;
        return left + " " + right;
    }

    private static void add(LinkedHashSet<String> parts, String value) {
        if (value != null && !value.isBlank()) {
            parts.add(value.trim());
        }
    }

    private static SimpleClientHttpRequestFactory requestFactory(int timeoutMs) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        Duration timeout = Duration.ofMillis(Math.max(500, timeoutMs));
        factory.setConnectTimeout(timeout);
        factory.setReadTimeout(timeout);
        return factory;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record PhotonResponse(List<Feature> features) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record Feature(Geometry geometry, PhotonProperties properties) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record Geometry(List<Double> coordinates) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record PhotonProperties(
            String name,
            String street,
            String housenumber,
            String postcode,
            String city,
            String district,
            String state,
            String country,
            String type,
            @JsonProperty("osm_value") String osmValue) {
    }
}
