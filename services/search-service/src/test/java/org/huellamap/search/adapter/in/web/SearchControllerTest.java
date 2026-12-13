package org.huellamap.search.adapter.in.web;

import co.elastic.clients.elasticsearch._types.ElasticsearchException;
import co.elastic.clients.elasticsearch._types.ErrorResponse;
import org.huellamap.search.application.port.in.SearchReportsUseCase;
import org.huellamap.search.config.SearchProperties;
import org.huellamap.search.config.SecurityConfig;
import org.huellamap.search.domain.GeoLocation;
import org.huellamap.search.domain.ReportType;
import org.huellamap.search.domain.SearchCriteria;
import org.huellamap.search.domain.SearchResult;
import org.huellamap.search.domain.Species;
import org.huellamap.search.support.Reports;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import java.util.List;
import java.util.Set;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(controllers = SearchController.class, properties = "API_CORS_ORIGINS=https://frontend.example.test")
@Import({SecurityConfig.class, ApiExceptionHandler.class})
@EnableConfigurationProperties(SearchProperties.class)
class SearchControllerTest {
    @Autowired
    MockMvc mvc;

    @MockitoBean
    SearchReportsUseCase search;

    private SearchCriteria lastCriteria() {
        ArgumentCaptor<SearchCriteria> captor = ArgumentCaptor.forClass(SearchCriteria.class);
        verify(search).search(captor.capture());
        return captor.getValue();
    }

    @Test
    void allowsOnlyApprovedOriginsAndReadPreflight() throws Exception {
        var allowed = org.springframework.test.web.servlet.request.MockMvcRequestBuilders.options("/api/search/reports")
                .header("Origin", "https://frontend.example.test")
                .header("Access-Control-Request-Method", "GET")
                .header("Access-Control-Request-Headers", "Authorization");
        mvc.perform(allowed).andExpect(status().isOk())
                .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.header()
                        .string("Access-Control-Allow-Origin", "https://frontend.example.test"));
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.options("/api/search/reports")
                        .header("Origin", "https://unapproved.example.test")
                        .header("Access-Control-Request-Method", "GET"))
                .andExpect(status().isForbidden());
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.options("/api/search/reports")
                        .header("Origin", "https://frontend.example.test")
                        .header("Access-Control-Request-Method", "POST"))
                .andExpect(status().isForbidden());
    }

    @Test
    void anonymousSearchReturnsAPublicPage() throws Exception {
        UUID id = UUID.randomUUID();
        when(search.search(any())).thenAnswer(call -> new SearchResult(
                List.of(new SearchResult.Hit(Reports.document(id), 120.5)), 41, call.getArgument(0, SearchCriteria.class).page()));

        mvc.perform(get("/api/search/reports").param("page", "2").param("size", "10"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items[0].id").value(id.toString()))
                .andExpect(jsonPath("$.items[0].latitude").value(-0.181))
                .andExpect(jsonPath("$.items[0].distanceMeters").value(120.5))
                .andExpect(jsonPath("$.items[0].publisherId").doesNotExist())
                .andExpect(jsonPath("$.page").value(2))
                .andExpect(jsonPath("$.size").value(10))
                .andExpect(jsonPath("$.totalElements").value(41))
                .andExpect(jsonPath("$.totalPages").value(5))
                .andExpect(jsonPath("$.sort").value("NEWEST"));
    }

    @Test
    void mapsEveryFilterToTheCriteria() throws Exception {
        when(search.search(any())).thenAnswer(call -> new SearchResult(List.of(), 0, call.getArgument(0, SearchCriteria.class).page()));

        mvc.perform(get("/api/search/reports")
                        .param("q", "collar rojo").param("type", "LOST").param("type", "SIGHTED")
                        .param("species", "DOG").param("sex", "FEMALE").param("breed", "Mestizo")
                        .param("color", "Negro").param("color", "Blanco").param("locality", "Iñaquito")
                        .param("animalSize", "Mediano").param("ageRange", "Adulto")
                        .param("nearLatitude", "-0.18").param("nearLongitude", "-78.48").param("radiusMeters", "1500")
                        .param("sort", "DISTANCE"))
                .andExpect(status().isOk());

        SearchCriteria criteria = lastCriteria();
        assertThat(criteria.text()).isEqualTo("collar rojo");
        assertThat(criteria.types()).isEqualTo(Set.of(ReportType.LOST, ReportType.SIGHTED));
        assertThat(criteria.species()).containsExactly(Species.DOG);
        assertThat(criteria.colors()).containsExactly("Negro", "Blanco");
        assertThat(criteria.size()).isEqualTo("Mediano");
        assertThat(criteria.near()).isEqualTo(new SearchCriteria.GeoFilter(new GeoLocation(-0.18, -78.48), 1500));
        assertThat(criteria.sort()).isEqualTo(SearchCriteria.SortOrder.DISTANCE);
    }

    @Test
    void defaultsRadiusWhenOnlyCentreIsGiven() throws Exception {
        when(search.search(any())).thenAnswer(call -> new SearchResult(List.of(), 0, call.getArgument(0, SearchCriteria.class).page()));

        mvc.perform(get("/api/search/reports").param("nearLatitude", "1").param("nearLongitude", "2"))
                .andExpect(status().isOk());

        assertThat(lastCriteria().near().radiusMeters()).isEqualTo(SearchController.DEFAULT_RADIUS_METERS);
    }

    @Test
    void rejectsInvalidRequestsWithProblemDetails() throws Exception {
        mvc.perform(get("/api/search/reports").param("type", "DRAGON"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.detail").value("Parameter 'type' has an invalid value."));
        mvc.perform(get("/api/search/reports").param("size", "500")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/search/reports").param("page", "9999")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/search/reports").param("nearLatitude", "1")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/search/reports").param("radiusMeters", "10")).andExpect(status().isBadRequest());
        mvc.perform(get("/api/search/reports").param("nearLatitude", "95").param("nearLongitude", "0"))
                .andExpect(status().isBadRequest());
        mvc.perform(get("/api/search/reports").param("sort", "DISTANCE")).andExpect(status().isBadRequest());
        verify(search, never()).search(any());
    }

    @Test
    void hidesIndexFailuresBehind503() throws Exception {
        when(search.search(any())).thenThrow(new ElasticsearchException("search",
                ErrorResponse.of(e -> e.status(500).error(c -> c.type("internal").reason("shard failure details")))));

        mvc.perform(get("/api/search/reports"))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.detail").value("Search is temporarily unavailable. Try again shortly."));
    }

    @Test
    void validTokenIsAcceptedAndInvalidTokenIsRejected() throws Exception {
        when(search.search(any())).thenAnswer(call -> new SearchResult(List.of(), 0, call.getArgument(0, SearchCriteria.class).page()));

        mvc.perform(get("/api/search/reports").with(jwt())).andExpect(status().isOk());
        mvc.perform(get("/api/search/reports").header("Authorization", "Bearer not-a-jwt"))
                .andExpect(status().isUnauthorized());
    }

    @Test
    void everythingElseIsDenied() throws Exception {
        mvc.perform(post("/api/search/reports")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/search/admin")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/search/admin").with(jwt())).andExpect(status().isForbidden());
    }
}
