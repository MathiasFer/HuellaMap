package org.huellamap.map.application;

import org.huellamap.map.domain.BoundingBox;
import org.huellamap.map.domain.DensityPolicy;
import org.huellamap.map.domain.GridArea;
import org.huellamap.map.domain.MapFilters;
import org.huellamap.map.domain.ReportType;
import org.huellamap.map.domain.Species;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** Output port: geographic queries over the reports active at {@code now}. */
public interface MapReader {
    /** Reports listed when several share one approximate location. */
    int STACK_LIMIT = 20;

    List<Group> groups(GridArea area, MapFilters filters, Instant now);

    List<DensityPolicy.CellCount> density(GridArea area, MapFilters filters, Instant now);

    /**
     * The reports of one grid cell.
     *
     * @param bounds  their extent, or null when they all share one location
     * @param reports the reports themselves when they share one location (at most
     *                {@link #STACK_LIMIT}, newest first), otherwise empty
     */
    record Group(double latitude, double longitude, long count, BoundingBox bounds, List<Pin> reports) {
    }

    record Pin(UUID id, ReportType type, Species species, String locality, Instant publishedAt) {
    }
}
