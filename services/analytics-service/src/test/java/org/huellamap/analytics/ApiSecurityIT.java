package org.huellamap.analytics;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.huellamap.analytics.adapter.in.web.IndicatorResponses;
import org.huellamap.analytics.support.Events;
import org.huellamap.analytics.support.IntegrationTestSupport;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** Authorization, validation, privacy and error responses of the REST API; checks the OpenAPI contract. */
@SpringBootTest(properties = {"API_CORS_ORIGINS=https://frontend.example.test",
        "management.prometheus.metrics.export.enabled=true",
        "management.endpoints.web.exposure.include=health,info,metrics,prometheus"})
@AutoConfigureMockMvc
class ApiSecurityIT extends IntegrationTestSupport {
    /** The versioned contract, relative to the module (Maven runs tests from there). */
    private static final Path CONTRACT = Path.of("..", "..", "contracts", "openapi", "analytics-service.json");
    private static final Path GENERATED = Path.of("target", "openapi", "analytics-service.json");

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        registerInfrastructure(registry, "api", 1);
    }

    @Autowired
    private MockMvc mvc;
    @Autowired
    private JdbcTemplate jdbc;

    @AfterEach
    void clean() {
        jdbc.update("DELETE FROM source_coverage");
        jdbc.update("DELETE FROM quarantined_event");
    }

    private static MockHttpServletRequestBuilder as(String role, MockHttpServletRequestBuilder request) {
        return request.with(jwt().authorities(new SimpleGrantedAuthority("ROLE_" + role)));
    }

    @Test
    void allowsOnlyApprovedOriginsAndReadPreflight() throws Exception {
        var allowed = org.springframework.test.web.servlet.request.MockMvcRequestBuilders.options("/api/analytics/reports/summary")
                .header("Origin", "https://frontend.example.test")
                .header("Access-Control-Request-Method", "GET")
                .header("Access-Control-Request-Headers", "Authorization");
        mvc.perform(allowed).andExpect(status().isOk())
                .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.header()
                        .string("Access-Control-Allow-Origin", "https://frontend.example.test"));
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.options("/api/analytics/reports/summary")
                        .header("Origin", "https://unapproved.example.test")
                        .header("Access-Control-Request-Method", "GET"))
                .andExpect(status().isForbidden());
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.options("/api/analytics/reports/summary")
                        .header("Origin", "https://frontend.example.test")
                        .header("Access-Control-Request-Method", "POST"))
                .andExpect(status().isForbidden());
    }

    @Test
    void everyAccountReadsTheIndicatorsAndOnlyAdminOperates() throws Exception {
        mvc.perform(get("/api/analytics/reports/summary")).andExpect(status().isUnauthorized());
        mvc.perform(as("offline_access", get("/api/analytics/reports/summary"))).andExpect(status().isForbidden());
        for (String role : new String[]{"USER", "ORGANIZATION", "ADMIN"}) {
            for (String path : new String[]{"summary", "distribution?dimension=SEX", "trend?granularity=DAY", "dashboard"}) {
                mvc.perform(as(role, get("/api/analytics/reports/" + path))).andExpect(status().isOk());
            }
        }

        for (String role : new String[]{"USER", "ORGANIZATION"}) {
            mvc.perform(as(role, get("/api/analytics/admin/quarantine"))).andExpect(status().isForbidden());
            mvc.perform(as(role, post("/api/analytics/admin/quarantine/1/retry"))).andExpect(status().isForbidden());
            mvc.perform(as(role, post("/api/analytics/admin/quarantine/1/discard"))).andExpect(status().isForbidden());
            mvc.perform(as(role, get("/actuator/metrics"))).andExpect(status().isForbidden());
            mvc.perform(as(role, get("/actuator/health/consumer"))).andExpect(status().isForbidden());
            mvc.perform(as(role, get("/api/other"))).andExpect(status().isForbidden());
        }
        mvc.perform(as("ADMIN", get("/api/analytics/admin/quarantine"))).andExpect(status().isOk());
        mvc.perform(as("ADMIN", get("/actuator/metrics"))).andExpect(status().isOk());
        mvc.perform(as("ADMIN", post("/api/analytics/reports/summary"))).andExpect(status().isForbidden());
        mvc.perform(as("ADMIN", get("/api/other"))).andExpect(status().isForbidden());
    }

    @Test
    void onlyTheAccountOfPrometheusReadsItsMetricsAndNothingElse() throws Exception {
        mvc.perform(get("/actuator/prometheus")).andExpect(status().isUnauthorized());
        for (String role : new String[]{"USER", "ORGANIZATION", "ADMIN"}) {
            mvc.perform(as(role, get("/actuator/prometheus"))).andExpect(status().isForbidden());
        }
        mvc.perform(as("METRICS_READER", get("/actuator/prometheus"))).andExpect(status().isOk());
        for (String path : new String[]{"/actuator/metrics", "/actuator/health/consumer", "/api/analytics/reports/summary",
                "/api/analytics/admin/quarantine"}) {
            mvc.perform(as("METRICS_READER", get(path))).andExpect(status().isForbidden());
        }
    }

    @Test
    void healthAndApiDescriptionArePublic() throws Exception {
        mvc.perform(get("/actuator/health/readiness")).andExpect(status().isOk());
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());
        mvc.perform(get("/actuator/health")).andExpect(status().isOk())
                .andExpect(jsonPath("$.components").doesNotExist());
        mvc.perform(get("/actuator/health/consumer")).andExpect(status().isUnauthorized());
        mvc.perform(as("ORGANIZATION", get("/actuator/health/consumer"))).andExpect(status().isForbidden());
        mvc.perform(as("ADMIN", get("/actuator/health/consumer"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.components.analyticsConsumer.details.consumer").value("disabled"));
    }

    @Test
    void everyIndicatorResponseCarriesTheNoticeFiltersPrivacyAndDataStatus() throws Exception {
        for (String path : new String[]{"summary", "distribution?dimension=SEX", "trend?granularity=DAY", "dashboard"}) {
            mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/" + path)))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.notice").value(IndicatorResponses.NOTICE))
                    .andExpect(jsonPath("$.filters.timeZone").value("America/Guayaquil"))
                    .andExpect(jsonPath("$.privacy.minimumGroupSize").value(5))
                    .andExpect(jsonPath("$.dataStatus.complete").value(false))
                    .andExpect(jsonPath("$.generatedAt").exists());
        }
        assertThat(IndicatorResponses.NOTICE).contains("esquema 1", "esquema 2", "dataStatus");
    }

    @Test
    void anEmptyOrSmallCohortIsSuppressedForEveryRole() throws Exception {
        for (String role : new String[]{"USER", "ORGANIZATION", "ADMIN"}) {
            mvc.perform(as(role, get("/api/analytics/reports/summary").param("locality", "Tumbaco")))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.privacy.suppressed").value(true))
                    .andExpect(jsonPath("$.data").doesNotExist())
                    .andExpect(jsonPath("$.filters.locality").value("Tumbaco"));
        }
    }

    @Test
    void dataStatusSeparatesHistoricalCoverageFromCurrentIntegrity() throws Exception {
        String source = topic("api");
        publish(source, 0, "synthetic", "{}");
        long latest = publish(source, 0, "synthetic", "{}");
        jdbc.update("INSERT INTO source_coverage (topic, partition_no, first_offset, last_offset) VALUES (?, 0, 1, ?)",
                source, latest);
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary")))
                .andExpect(jsonPath("$.dataStatus.historyFromBeginning").value(false))
                .andExpect(jsonPath("$.dataStatus.currentIntegrity").value(true))
                .andExpect(jsonPath("$.dataStatus.complete").value(false))
                .andExpect(jsonPath("$.dataStatus.warnings[0]").value(containsString("La cobertura histórica no se pudo comprobar")));

        jdbc.update("UPDATE source_coverage SET first_offset = 0");
        jdbc.update("INSERT INTO quarantined_event (topic, partition_no, record_offset, reason_code)"
                + " VALUES ('t', 0, 3, 'X')");
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary")))
                .andExpect(jsonPath("$.dataStatus.historyFromBeginning").value(true))
                .andExpect(jsonPath("$.dataStatus.currentIntegrity").value(false))
                .andExpect(jsonPath("$.dataStatus.openQuarantine").value(1))
                .andExpect(jsonPath("$.dataStatus.complete").value(false));

        jdbc.update("UPDATE quarantined_event SET status = 'DISCARDED', resolved_at = now()");
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary")))
                .andExpect(jsonPath("$.dataStatus.complete").value(true));
    }

    @Test
    void invalidQueriesAreRejectedWithSpanishProblemDetails() throws Exception {
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary")
                        .param("from", "2026-12-01").param("to", "2026-11-30")))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.detail").value("La fecha 'from' no puede ser posterior a 'to'."));
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary")
                        .param("from", "2020-01-01").param("to", "2026-01-31")))
                .andExpect(status().isBadRequest());
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/trend").param("granularity", "DAY")
                        .param("from", "2024-01-01").param("to", "2025-12-31")))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.detail").value("El rango es demasiado largo para esa granularidad; usa WEEK o MONTH."));
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary").param("type", "PARROT")))
                .andExpect(status().isBadRequest());
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary").param("from", "ayer")))
                .andExpect(status().isBadRequest());
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/distribution")))
                .andExpect(status().isBadRequest());
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary").param("locality", "x".repeat(101))))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.detail").value("La localidad admite hasta 100 caracteres."));
        mvc.perform(as("ADMIN", get("/api/analytics/admin/quarantine").param("limit", "500")))
                .andExpect(status().isBadRequest());
        mvc.perform(as("ADMIN", post("/api/analytics/admin/quarantine/42/discard")))
                .andExpect(status().isNotFound());
    }

    @Test
    void partialMonthsAndEmptyOrRepeatedFiltersAreRejected() throws Exception {
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary")
                        .param("from", "2026-11-03").param("to", "2026-11-30")))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.detail").value(containsString("meses completos")));
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary")
                        .param("from", "2026-11-01").param("to", "2026-11-20")))
                .andExpect(status().isBadRequest());
        for (String[] filter : new String[][]{{"type", ""}, {"type", "  "}, {"species", ""}, {"locality", " "}}) {
            mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary").param(filter[0], filter[1])))
                    .andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.detail").exists());
        }
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary").param("type", "LOST", "FOUND")))
                .andExpect(status().isBadRequest());
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary").param("species", "DOG")))
                .andExpect(status().isOk());
        mvc.perform(as("ORGANIZATION", get("/api/analytics/reports/summary").param("species", "dog")))
                .andExpect(status().isBadRequest());
    }

    @Test
    void theGeneratedOpenApiMatchesTheVersionedContract() throws Exception {
        String body = mvc.perform(get("/v3/api-docs")).andExpect(status().isOk()).andReturn().getResponse()
                .getContentAsString(StandardCharsets.UTF_8);
        JsonNode api = Events.JSON.readTree(body);
        // Written for review only; the versioned contract is never modified by the build.
        Files.createDirectories(GENERATED.getParent());
        Files.writeString(GENERATED, Events.JSON.writerWithDefaultPrettyPrinter().writeValueAsString(api) + "\n");

        assertThat(api.at("/paths").fieldNames()).toIterable().contains(
                "/api/analytics/reports/summary", "/api/analytics/reports/distribution",
                "/api/analytics/reports/trend", "/api/analytics/reports/dashboard",
                "/api/analytics/admin/quarantine", "/api/analytics/admin/quarantine/{id}/retry",
                "/api/analytics/admin/quarantine/{id}/discard");
        assertThat(body).doesNotContain("publisherId", "actorId");
        for (String path : new String[]{"summary", "distribution", "trend", "dashboard"}) {
            assertThat(api.at("/paths/~1api~1analytics~1reports~1" + path + "/get/responses").fieldNames())
                    .toIterable().as(path).contains("200", "400", "401", "403", "503");
        }
        assertThat(api.at("/paths/~1api~1analytics~1admin~1quarantine~1{id}~1retry/post/responses").fieldNames())
                .toIterable().contains("200", "404", "409", "503");

        assertThat(Files.exists(CONTRACT)).as("contract %s", CONTRACT.toAbsolutePath()).isTrue();
        JsonNode contract = Events.JSON.readTree(Files.readString(CONTRACT));
        assertThat(withoutServers(api))
                .as("OpenAPI generated in %s differs from %s; review it and update the contract deliberately",
                        GENERATED.toAbsolutePath(), CONTRACT.toAbsolutePath())
                .isEqualTo(withoutServers(contract));
    }

    /** The server URL depends on how the spec is served, not on the API. */
    private static JsonNode withoutServers(JsonNode spec) {
        ObjectNode copy = spec.deepCopy();
        copy.remove("servers");
        return copy;
    }
}
