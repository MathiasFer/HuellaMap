package org.huellamap.map.adapter.in.web;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import org.huellamap.map.application.MapQueryService;
import org.huellamap.map.domain.BoundingBox;
import org.huellamap.map.domain.MapFilters;
import org.huellamap.map.domain.ReportType;
import org.huellamap.map.domain.Species;
import org.springdoc.core.annotations.ParameterObject;
import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDate;
import java.util.Collection;
import java.util.HashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;

@RestController
@RequestMapping("/api/map")
@Tag(name = "Map", description = "Public geographic exploration of the reports that are active now")
public class MapController {
    private final MapQueryService queries;

    public MapController(MapQueryService queries) {
        this.queries = queries;
    }

    @GetMapping("/reports")
    @Operation(summary = "Markers and clusters of a visible area",
            description = "The area is extended to whole map cells, so reports just outside it may be included.")
    ResponseEntity<MapResponses.MapReports> reports(@Valid @ParameterObject Viewport viewport,
                                                    @ParameterObject Filters filters) {
        return answer(MapResponses.MapReports.of(queries.groups(viewport.box(), viewport.zoom(), filters.toDomain())));
    }

    @GetMapping("/density")
    @Operation(summary = "Heatmap cells and the five areas with most active reports")
    ResponseEntity<MapResponses.Density> density(@Valid @ParameterObject Viewport viewport,
                                                 @ParameterObject Filters filters) {
        return answer(MapResponses.Density.of(queries.density(viewport.box(), viewport.zoom(), filters.toDomain())));
    }

    /** Clients keep the answer but ask again every time; an unchanged one costs an empty 304. */
    private static <T> ResponseEntity<T> answer(T body) {
        return ResponseEntity.ok().cacheControl(CacheControl.noCache().cachePublic()).body(body);
    }

    record Viewport(@NotNull Double west, @NotNull Double south, @NotNull Double east, @NotNull Double north,
                    @NotNull Integer zoom) {
        BoundingBox box() {
            return new BoundingBox(west, south, east, north);
        }
    }

    record Filters(
            @Parameter(description = "Report types; all when absent") List<ReportType> type,
            @Parameter(description = "Species; all when absent") List<Species> species,
            @Parameter(description = "First publication day (Ecuador) of the reports that are active now")
            @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate publishedFrom,
            @Parameter(description = "Last publication day (Ecuador), included, of the reports that are active now")
            @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate publishedTo,
            @Parameter(description = "Reserved. Rejected while report events carry no reliable provenance")
            List<String> source) {
        MapFilters toDomain() {
            return new MapFilters(set(type), set(species), publishedFrom, publishedTo, set(source));
        }

        private static <T> Set<T> set(Collection<T> values) {
            Set<T> set = new HashSet<>(values == null ? List.of() : values);
            set.removeIf(Objects::isNull);
            return set;
        }
    }
}
