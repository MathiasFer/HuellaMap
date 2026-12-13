package org.huellamap.reports.api;

import org.huellamap.reports.application.GeocodingService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

@RestController
@RequestMapping("/api/geocoding")
public class GeocodingController {
    private final GeocodingService geocoding;

    public GeocodingController(GeocodingService geocoding) {
        this.geocoding = geocoding;
    }

    @GetMapping("/search")
    public List<GeocodingSuggestion> search(
            @RequestParam(name = "q", required = false) String query,
            @RequestParam(defaultValue = "5") int limit) {
        return geocoding.search(query, limit);
    }

    @GetMapping("/reverse")
    public ResponseEntity<GeocodingSuggestion> reverse(
            @RequestParam double latitude,
            @RequestParam double longitude) {
        return geocoding.reverse(latitude, longitude)
                .map(ResponseEntity::ok)
                .orElseGet(() -> ResponseEntity.notFound().build());
    }
}
