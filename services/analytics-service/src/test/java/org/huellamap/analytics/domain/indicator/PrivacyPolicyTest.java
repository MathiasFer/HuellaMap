package org.huellamap.analytics.domain.indicator;

import org.huellamap.analytics.domain.ReportType;
import org.huellamap.analytics.domain.Species;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.time.YearMonth;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class PrivacyPolicyTest {
    private final PrivacyPolicy policy = new PrivacyPolicy(5);
    private static final LocalDate JAN = LocalDate.of(2027, 1, 1);
    private static final LocalDate FEB = LocalDate.of(2027, 2, 1);

    @Test
    void aCohortBelowTheMinimumIsSuppressed() {
        assertThat(policy.allows(4, Map.of(JAN, new long[]{4}))).isFalse();
        assertThat(policy.allows(0, Map.of())).isFalse();
        assertThat(policy.allows(5, Map.of(JAN, new long[]{5}))).isTrue();
    }

    @Test
    void aSmallMonthInsideALargeCohortIsSuppressedSoWindowsCannotBeDifferenced() {
        // January alone is fine; adding February (2 reports) would reveal them as a difference.
        assertThat(policy.allows(12, Map.of(JAN, new long[]{10}))).isTrue();
        assertThat(policy.allows(12, Map.of(JAN, new long[]{10}, FEB, new long[]{2}))).isFalse();
        assertThat(policy.allows(10, Map.of(JAN, new long[]{10}, FEB, new long[]{0}))).isTrue();
    }

    @Test
    void aSmallDifferenceWithABroaderQueryIsSuppressedSoFiltersCannotBeDifferenced() {
        // Locality: 9 reports; 8 of them dogs. Dogs-only would reveal the other one by subtraction.
        assertThat(policy.allows(8, Map.of(JAN, new long[]{8, 9}))).isFalse();
        assertThat(policy.allows(5, Map.of(JAN, new long[]{5, 10}))).isTrue();
    }

    @Test
    void smallCellsAreWithheldWithAComplementaryCellWhenOnlyOneIs() {
        assertThat(policy.suppress(List.of(20L, 3L, 7L, 0L))).isEqualTo(Arrays.asList(20L, null, null, 0L));
        assertThat(policy.suppress(List.of(20L, 3L, 2L))).isEqualTo(Arrays.asList(20L, null, null));
        assertThat(policy.suppress(List.of(20L, 6L, 0L))).isEqualTo(List.of(20L, 6L, 0L));
        assertThat(policy.single(4)).isNull();
        assertThat(policy.single(0)).isZero();
    }

    @Test
    void broaderQueriesDropEveryCombinationOfFilters() {
        IndicatorQuery query = IndicatorQuery.months(YearMonth.of(2027, 1), YearMonth.of(2027, 3), ReportType.LOST,
                Species.DOG, "Tumbaco");

        List<IndicatorQuery> broader = query.withBroaderFilters();

        assertThat(broader).hasSize(8).first().isEqualTo(query);
        assertThat(broader).contains(IndicatorQuery.months(YearMonth.of(2027, 1), YearMonth.of(2027, 3), null, null, null));
        assertThat(IndicatorQuery.months(YearMonth.of(2027, 1), YearMonth.of(2027, 1), null, null, "Tumbaco")
                .withBroaderFilters()).hasSize(2);
    }

    @Test
    void queriesCoverWholeMonths() {
        assertThatThrownBy(() -> new IndicatorQuery(LocalDate.of(2027, 1, 2), LocalDate.of(2027, 1, 31), null, null, null))
                .isInstanceOfSatisfying(InvalidIndicatorQueryException.class,
                        e -> assertThat(e.reason()).isEqualTo(InvalidIndicatorQueryException.Reason.WHOLE_MONTHS));
        assertThatThrownBy(() -> new IndicatorQuery(LocalDate.of(2027, 1, 1), LocalDate.of(2027, 1, 30), null, null, null))
                .isInstanceOf(InvalidIndicatorQueryException.class);
        assertThatThrownBy(() -> new PrivacyPolicy(1)).isInstanceOf(IllegalArgumentException.class);
    }
}
