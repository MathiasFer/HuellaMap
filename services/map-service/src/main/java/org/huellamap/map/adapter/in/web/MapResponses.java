package org.huellamap.map.adapter.in.web;

import com.fasterxml.jackson.annotation.JsonInclude;
import io.swagger.v3.oas.annotations.media.Schema;
import org.huellamap.map.application.MapQueryService;
import org.huellamap.map.application.MapReader;
import org.huellamap.map.domain.BoundingBox;
import org.huellamap.map.domain.DensityPolicy.CellCount;
import org.huellamap.map.domain.GridArea;
import org.huellamap.map.domain.ReportType;
import org.huellamap.map.domain.Species;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** Public JSON of the map. It carries no timestamp of its own, so equal answers share an ETag. */
final class MapResponses {
    static final String NOTICE = "Solo se muestran reportes activos, en ubicaciones aproximadas. Las fechas filtran "
            + "por el día de publicación.";

    private MapResponses() {
    }

    enum Basis { ACTIVE_REPORTS }

    @Schema(description = "Active reports of the requested area, grouped by map cell.")
    record MapReports(
            @Schema(description = "Always the reports that are active now, whatever the dates requested.") Basis basis,
            @Schema(description = "Coordinates are rounded to three decimals, about 110 metres.")
            boolean approximateLocations,
            String notice, long total, List<Group> groups) {
        static MapReports of(List<MapReader.Group> groups) {
            return new MapReports(Basis.ACTIVE_REPORTS, true, NOTICE,
                    groups.stream().mapToLong(MapReader.Group::count).sum(), groups.stream().map(Group::of).toList());
        }
    }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    @Schema(description = "One report, several reports in one approximate location (both list 'reports'), or a cluster "
            + "to zoom into (with 'bounds').")
    record Group(double latitude, double longitude, long count, Bounds bounds, List<Pin> reports) {
        static Group of(MapReader.Group group) {
            return new Group(rounded(group.latitude()), rounded(group.longitude()), group.count(),
                    group.bounds() == null ? null : Bounds.of(group.bounds()),
                    group.reports().stream().map(Pin::of).toList());
        }
    }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    record Pin(UUID id, ReportType type, Species species, String locality, Instant publishedAt) {
        static Pin of(MapReader.Pin pin) {
            return new Pin(pin.id(), pin.type(), pin.species(), pin.locality(), pin.publishedAt());
        }
    }

    @Schema(description = "Concentration of active reports in cells of at least 500 metres. Cells and areas with "
            + "fewer than minimumReports are never returned.")
    record Density(Basis basis, String notice, int minimumReports,
                   @Schema(description = "Whether some cell was left out for having too few reports.") boolean withheld,
                   @Schema(description = "Narrowest cell of this answer, in metres on the ground.") long cellMeters,
                   List<Cell> cells, List<Area> topAreas) {
        static Density of(MapQueryService.Density density) {
            GridArea area = density.area();
            GridArea ranking = density.ranking();
            return new Density(Basis.ACTIVE_REPORTS, NOTICE, density.minimumReports(), density.withheld(),
                    (long) Math.floor(area.narrowestCellMeters()),
                    density.cells().stream().map(cell -> new Cell(bounds(area, cell), cell.count())).toList(),
                    density.topAreas().stream()
                            .map(cell -> new Area(cell.locality(), cell.count(), bounds(ranking, cell))).toList());
        }

        private static Bounds bounds(GridArea area, CellCount cell) {
            return Bounds.of(area.cellBounds(cell.column(), cell.row()));
        }
    }

    record Cell(Bounds bounds, long count) {
    }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    @Schema(description = "One of the areas with most active reports, named after its most frequent locality.")
    record Area(String locality, long count, Bounds bounds) {
    }

    record Bounds(double west, double south, double east, double north) {
        static Bounds of(BoundingBox box) {
            return new Bounds(rounded(box.west()), rounded(box.south()), rounded(box.east()), rounded(box.north()));
        }
    }

    private static double rounded(double degrees) {
        return Math.round(degrees * 1e6) / 1e6;
    }
}
