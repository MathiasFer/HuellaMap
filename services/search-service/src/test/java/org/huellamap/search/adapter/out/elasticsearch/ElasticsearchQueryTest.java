package org.huellamap.search.adapter.out.elasticsearch;

import co.elastic.clients.json.JsonpUtils;
import org.huellamap.search.domain.GeoLocation;
import org.huellamap.search.domain.ReportType;
import org.huellamap.search.domain.SearchCriteria;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.List;
import java.util.Set;

import static org.assertj.core.api.Assertions.assertThat;

/** Query construction without a cluster; behaviour against a real index is covered by the ITs. */
class ElasticsearchQueryTest {
    private static final Instant NOW = Instant.parse("2026-12-11T12:00:00Z");

    private static String json(Object value) {
        return JsonpUtils.toJsonString(value, new co.elastic.clients.json.jackson.JacksonJsonpMapper());
    }

    @Test
    void visibilityFiltersAreAlwaysPresent() {
        SearchCriteria none = new SearchCriteria(null, null, null, null, null, null, null, null, null, null, null, null);

        String query = json(ElasticsearchReportIndex.query(none, NOW));

        assertThat(query).contains("\"status\":{\"value\":\"PUBLISHED\"}");
        assertThat(query).contains("\"validUntil\":{\"gt\":\"2026-12-11T12:00:00Z\"}");
    }

    @Test
    void combinesFiltersTextAndGeo() {
        SearchCriteria criteria = new SearchCriteria("perro negro", Set.of(ReportType.LOST), null, null, "Mestizo",
                List.of("Negro"), "Iñaquito", null, null,
                new SearchCriteria.GeoFilter(new GeoLocation(-0.18, -78.48), 2500), null, null);

        String query = json(ElasticsearchReportIndex.query(criteria, NOW));

        assertThat(query).contains("\"type\":[\"LOST\"]", "\"breed\":{\"value\":\"Mestizo\"}",
                "\"colors\":{\"value\":\"Negro\"}", "\"geo_distance\"", "\"distance\":\"2500.0m\"",
                "\"cross_fields\"", "\"fuzziness\":\"AUTO\"");
    }

    @Test
    void everySortEndsWithTheIdTieBreaker() {
        SearchCriteria criteria = new SearchCriteria("perro", null, null, null, null, null, null, null, null,
                new SearchCriteria.GeoFilter(new GeoLocation(0, 0), 100), SearchCriteria.SortOrder.DISTANCE, null);

        String sort = json(ElasticsearchReportIndex.sort(criteria).get(1));

        assertThat(json(ElasticsearchReportIndex.sort(criteria).get(0))).contains("_geo_distance");
        assertThat(sort).contains("\"id\"");
    }
}
