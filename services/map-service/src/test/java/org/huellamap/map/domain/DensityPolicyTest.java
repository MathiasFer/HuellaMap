package org.huellamap.map.domain;

import org.huellamap.map.domain.DensityPolicy.CellCount;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class DensityPolicyTest {
    private final DensityPolicy policy = new DensityPolicy(5);

    private static CellCount cell(long column, long count) {
        return new CellCount(column, 0, count, null);
    }

    @Test
    void withholdsSmallGroupsAndRanksAtMostFiveAreas() {
        List<CellCount> cells = List.of(cell(1, 4), cell(2, 5), cell(3, 9), cell(4, 7), cell(5, 7), cell(6, 6), cell(7, 20));
        assertThat(policy.publishable(cells)).extracting(CellCount::column).containsExactly(2L, 3L, 4L, 5L, 6L, 7L);
        assertThat(policy.top(List.of(cell(1, 4)))).isEmpty();
    }

    @Test
    void theTopAreasAreSeparateSoOneHotspotDoesNotFillTheRanking() {
        List<CellCount> cells = List.of(cell(1, 90), cell(2, 80), cell(3, 70), cell(10, 60), cell(20, 50), cell(30, 40),
                cell(40, 30), new CellCount(2, 1, 85, null));
        assertThat(policy.top(cells)).extracting(CellCount::column).containsExactly(1L, 3L, 10L, 20L, 30L);
    }

    @Test
    void theMinimumCannotBeConfiguredBelowFive() {
        assertThatThrownBy(() -> new DensityPolicy(4)).isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void locationsAreAlwaysRoundedToThePublicPrecision() {
        assertThat(new GeoPoint(-0.180712, -78.467834)).isEqualTo(new GeoPoint(-0.181, -78.468));
        assertThatThrownBy(() -> new GeoPoint(91, 0)).isInstanceOf(IllegalArgumentException.class);
    }
}
