package org.huellamap.search.domain;

import org.huellamap.search.domain.SearchCriteria.GeoFilter;
import org.huellamap.search.domain.SearchCriteria.PageRequest;
import org.huellamap.search.domain.SearchCriteria.SortOrder;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class SearchCriteriaTest {
    private static final GeoFilter QUITO = new GeoFilter(new GeoLocation(-0.18, -78.48), 2_000);

    private static SearchCriteria criteria(String text, GeoFilter near, SortOrder sort, PageRequest page) {
        return new SearchCriteria(text, null, null, null, null, null, null, null, null, near, sort, page);
    }

    @Test
    void defaultsToRelevanceWithTextAndNewestWithout() {
        assertThat(criteria("perro", null, null, null).sort()).isEqualTo(SortOrder.RELEVANCE);
        assertThat(criteria("  ", null, null, null).sort()).isEqualTo(SortOrder.NEWEST);
        assertThat(criteria(null, null, null, null).page()).isEqualTo(new PageRequest(0, 20));
    }

    @Test
    void rejectsSortsWithoutTheirInputs() {
        assertThatThrownBy(() -> criteria(null, null, SortOrder.DISTANCE, null)).isInstanceOf(InvalidSearchException.class);
        assertThatThrownBy(() -> criteria(null, null, SortOrder.RELEVANCE, null)).isInstanceOf(InvalidSearchException.class);
        assertThat(criteria(null, QUITO, SortOrder.DISTANCE, null).sort()).isEqualTo(SortOrder.DISTANCE);
    }

    @Test
    void boundsPaginationByTheResultWindow() {
        assertThat(new PageRequest(3, 20).offset()).isEqualTo(60);
        assertThat(new PageRequest(199, 50).offset()).isEqualTo(9_950);
        assertThatThrownBy(() -> new PageRequest(200, 50)).isInstanceOf(InvalidSearchException.class);
        assertThatThrownBy(() -> new PageRequest(-1, 20)).isInstanceOf(InvalidSearchException.class);
        assertThatThrownBy(() -> new PageRequest(0, 51)).isInstanceOf(InvalidSearchException.class);
        assertThatThrownBy(() -> new PageRequest(0, 0)).isInstanceOf(InvalidSearchException.class);
    }

    @Test
    void validatesRadiusAndTextLength() {
        assertThatThrownBy(() -> new GeoFilter(new GeoLocation(0, 0), 0)).isInstanceOf(InvalidSearchException.class);
        assertThatThrownBy(() -> new GeoFilter(new GeoLocation(0, 0), 100_001)).isInstanceOf(InvalidSearchException.class);
        assertThatThrownBy(() -> criteria("x".repeat(201), null, null, null)).isInstanceOf(InvalidSearchException.class);
    }

    @Test
    void normalizesColors() {
        SearchCriteria criteria = new SearchCriteria(null, null, null, null, null,
                List.of(" Negro ", "Negro", "", "Blanco"), null, null, null, null, null, null);

        assertThat(criteria.colors()).containsExactly("Negro", "Blanco");
        assertThatThrownBy(() -> new SearchCriteria(null, null, null, null, null,
                List.of("a", "b", "c", "d", "e", "f"), null, null, null, null, null, null))
                .isInstanceOf(InvalidSearchException.class);
    }
}
