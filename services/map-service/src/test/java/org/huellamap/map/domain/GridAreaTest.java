package org.huellamap.map.domain;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class GridAreaTest {
    private static BoundingBox around(double latitude, double degrees) {
        return new BoundingBox(-78.5, latitude, -78.5 + degrees, latitude + degrees);
    }

    @ParameterizedTest
    @ValueSource(doubles = {-0.18, -5, 20, 41.4, 60, -75, 84})
    void heatmapCellsAreNeverNarrowerThan500MetresAtAnyZoomOrLatitude(double latitude) {
        for (int zoom = 10; zoom <= GridArea.MAX_ZOOM; zoom++) {
            BoundingBox box = around(latitude, 0.01);
            assertThat(GridArea.density(box, zoom).narrowestCellMeters()).isGreaterThanOrEqualTo(500);
            assertThat(GridArea.topAreas(box, zoom).narrowestCellMeters()).isGreaterThanOrEqualTo(500);
        }
        assertThat(GridArea.density(around(-0.18, 0.01), 19).narrowestCellMeters()).isBetween(500.0, 620.0);
    }

    @Test
    void theAreaCoversTheViewportWithWholeCellsAndMovesOnlyByCells() {
        BoundingBox box = new BoundingBox(-78.49, -0.19, -78.47, -0.17);
        GridArea area = GridArea.clusters(box, 15);
        BoundingBox covered = area.bounds();
        assertThat(covered.west()).isLessThanOrEqualTo(box.west());
        assertThat(covered.south()).isLessThanOrEqualTo(box.south());
        assertThat(covered.east()).isGreaterThanOrEqualTo(box.east());
        assertThat(covered.north()).isGreaterThanOrEqualTo(box.north());

        double cell = 360.0 / (1 << 17);
        BoundingBox inside = new BoundingBox(covered.west() + cell / 10, covered.south() + cell / 10,
                covered.east() - cell / 10, covered.north() - cell / 10);
        assertThat(GridArea.clusters(inside, 15)).isEqualTo(area);
    }

    @Test
    void theWholeWorldFitsAtLowZoomAndIsRejectedAtHighZoom() {
        BoundingBox world = new BoundingBox(-180, -90, 180, 90);
        assertThat(GridArea.clusters(world, 0)).isEqualTo(new GridArea(2, 0, 0, 3, 3));
        assertThat(GridArea.density(world, 0).level()).isLessThanOrEqualTo(3);
        assertThatThrownBy(() -> GridArea.clusters(world, 10)).isInstanceOfSatisfying(InvalidMapQueryException.class,
                exception -> assertThat(exception.reason()).isEqualTo(InvalidMapQueryException.Reason.AREA_TOO_LARGE));
        assertThatThrownBy(() -> GridArea.clusters(world, 20)).isInstanceOf(InvalidMapQueryException.class);
        assertThatThrownBy(() -> new BoundingBox(10, 0, -10, 5)).isInstanceOf(InvalidMapQueryException.class);
        assertThatThrownBy(() -> new BoundingBox(Double.NaN, 0, 1, 5)).isInstanceOf(InvalidMapQueryException.class);
    }
}
