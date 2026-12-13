package org.huellamap.search.adapter.in.web;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import io.swagger.v3.oas.annotations.tags.Tag;
import org.huellamap.search.application.port.in.SearchReportsUseCase;
import org.huellamap.search.domain.GeoLocation;
import org.huellamap.search.domain.InvalidSearchException;
import org.huellamap.search.domain.ReportType;
import org.huellamap.search.domain.SearchCriteria;
import org.huellamap.search.domain.SearchResult;
import org.huellamap.search.domain.Sex;
import org.huellamap.search.domain.Species;
import org.springframework.http.ProblemDetail;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Set;

@RestController
@RequestMapping("/api/search")
@Tag(name = "Search", description = "Public search over published reports. Served from the Elasticsearch projection only.")
public class SearchController {
    static final double DEFAULT_RADIUS_METERS = 5_000;

    private final SearchReportsUseCase search;

    public SearchController(SearchReportsUseCase search) {
        this.search = search;
    }

    @GetMapping("/reports")
    @Operation(summary = "Search published reports",
            description = "Anonymous access, like the Reports public listing. Only published, unexpired reports are returned; "
                    + "closed, removed and expired reports never appear. A bearer token is optional and, if sent, must be valid.")
    @ApiResponse(responseCode = "200", description = "A page of results.")
    @ApiResponse(responseCode = "400", description = "Invalid filter, sort or page.",
            content = @Content(mediaType = "application/problem+json", schema = @Schema(implementation = ProblemDetail.class)))
    @ApiResponse(responseCode = "401", description = "A bearer token was sent but is not valid.")
    @ApiResponse(responseCode = "503", description = "The search index is temporarily unavailable.",
            content = @Content(mediaType = "application/problem+json", schema = @Schema(implementation = ProblemDetail.class)))
    public SearchPageResponse searchReports(
            @Parameter(description = "Free text over description, breed, colors, locality, size and age range. Tolerates small typos.")
            @RequestParam(required = false) String q,
            @Parameter(description = "Report types; repeat to combine (any of).")
            @RequestParam(name = "type", required = false) Set<ReportType> types,
            @Parameter(description = "Species; repeat to combine (any of).")
            @RequestParam(name = "species", required = false) Set<Species> species,
            @Parameter(description = "Sex; repeat to combine (any of).")
            @RequestParam(name = "sex", required = false) Set<Sex> sexes,
            @Parameter(description = "Exact breed, case and accent insensitive.")
            @RequestParam(required = false) String breed,
            @Parameter(description = "Colors; repeat to require several (all of). Case and accent insensitive.")
            @RequestParam(name = "color", required = false) List<String> colors,
            @Parameter(description = "Exact locality name, case and accent insensitive.")
            @RequestParam(required = false) String locality,
            @Parameter(description = "Exact animal size as entered in the report (the Reports field `size`).")
            @RequestParam(required = false) String animalSize,
            @Parameter(description = "Exact age range as entered in the report.")
            @RequestParam(required = false) String ageRange,
            @Parameter(description = "Latitude of the search centre. Requires nearLongitude.")
            @RequestParam(required = false) Double nearLatitude,
            @Parameter(description = "Longitude of the search centre. Requires nearLatitude.")
            @RequestParam(required = false) Double nearLongitude,
            @Parameter(description = "Radius in metres around the centre, 1 to 100000. Defaults to 5000.")
            @RequestParam(required = false) Double radiusMeters,
            @Parameter(description = "Defaults to RELEVANCE with q, otherwise NEWEST. DISTANCE needs a centre.")
            @RequestParam(required = false) SearchCriteria.SortOrder sort,
            @Parameter(description = "Zero-based page number.")
            @RequestParam(defaultValue = "0") int page,
            @Parameter(description = "Page size, 1 to 50.")
            @RequestParam(defaultValue = "20") int size) {
        SearchCriteria criteria = new SearchCriteria(q, types, species, sexes, breed, colors, locality, animalSize,
                ageRange, near(nearLatitude, nearLongitude, radiusMeters), sort, new SearchCriteria.PageRequest(page, size));
        SearchResult result = search.search(criteria);
        return SearchPageResponse.from(result, criteria.sort());
    }

    private static SearchCriteria.GeoFilter near(Double latitude, Double longitude, Double radiusMeters) {
        if (latitude == null && longitude == null) {
            if (radiusMeters != null) {
                throw new InvalidSearchException("radiusMeters requires nearLatitude and nearLongitude.");
            }
            return null;
        }
        if (latitude == null || longitude == null) {
            throw new InvalidSearchException("nearLatitude and nearLongitude must be sent together.");
        }
        try {
            return new SearchCriteria.GeoFilter(new GeoLocation(latitude, longitude),
                    radiusMeters == null ? DEFAULT_RADIUS_METERS : radiusMeters);
        } catch (InvalidSearchException exception) {
            throw exception;
        } catch (IllegalArgumentException exception) {
            throw new InvalidSearchException(exception.getMessage());
        }
    }
}
