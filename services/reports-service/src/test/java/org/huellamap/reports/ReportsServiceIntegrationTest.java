package org.huellamap.reports;

import org.huellamap.reports.infrastructure.ObjectStorage;
import org.huellamap.reports.application.AnalysisRateLimiter;
import org.springframework.jdbc.core.JdbcTemplate;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@Testcontainers
@SpringBootTest(properties = {
        "huellamap.events.enabled=false",
        "N8N_ENABLED=false",
        "spring.kafka.listener.auto-startup=false",
        "spring.kafka.admin.auto-create=false"
})
@AutoConfigureMockMvc
class ReportsServiceIntegrationTest {
    @Container
    static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>(
            org.testcontainers.utility.DockerImageName.parse("postgis/postgis:16-3.4")
                    .asCompatibleSubstituteFor("postgres"))
            .withDatabaseName("reports")
            .withUsername("reports")
            .withPassword("integration-test-only");

    @DynamicPropertySource
    static void databaseProperties(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", POSTGRES::getJdbcUrl);
        registry.add("spring.datasource.username", POSTGRES::getUsername);
        registry.add("spring.datasource.password", POSTGRES::getPassword);
        registry.add("huellamap.security.issuer", () -> "http://localhost:9999/auth/realms/huellamap");
        registry.add("spring.security.oauth2.resourceserver.jwt.issuer-uri",
                () -> "http://localhost:9999/auth/realms/huellamap");
    }

    @Autowired
    MockMvc mockMvc;

    @Autowired
    AnalysisRateLimiter rateLimiter;

    @Autowired
    JdbcTemplate jdbc;

    @MockitoBean
    ObjectStorage storage;

    @BeforeEach
    void setUp() {
        when(storage.put(any(byte[].class), anyString())).thenReturn("report-images/test-object");
    }

    @Test
    void createsPublishesAndListsReportWithServerOwnedPublisherId() throws Exception {
        UUID owner = UUID.randomUUID();
        String reportId = createReport(owner, false);

        mockMvc.perform(get("/api/reports"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].id").value(reportId))
                .andExpect(jsonPath("$[0].publisherId").doesNotExist())
                .andExpect(jsonPath("$[0].status").value("PUBLISHED"))
                .andExpect(jsonPath("$[0].latitude").value(-0.181));

        mockMvc.perform(get("/api/reports")
                        .param("nearLatitude", "-0.181")
                        .param("nearLongitude", "-78.468")
                        .param("radiusMeters", "100"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].id").value(reportId));

        mockMvc.perform(get("/api/reports")
                        .param("nearLatitude", "0")
                        .param("nearLongitude", "0")
                        .param("radiusMeters", "100"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").isEmpty());

        mockMvc.perform(get("/api/reports/mine").with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].id").value(reportId));
    }

    @Test
    void onlyOwnerCanUpdateAndUnknownOwnershipFieldsAreRejected() throws Exception {
        UUID owner = UUID.randomUUID();
        UUID other = UUID.randomUUID();
        String reportId = createReport(owner, false);

        mockMvc.perform(patch("/api/reports/{id}", reportId)
                        .with(jwt().jwt(token -> token.subject(other.toString())))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"description\":\"Changed\"}"))
                .andExpect(status().isForbidden());

        mockMvc.perform(multipart("/api/reports")
                        .file(jsonPart("{\"type\":\"LOST\",\"species\":\"DOG\",\"sex\":\"UNKNOWN\","
                                + "\"size\":\"Small\",\"ageRange\":\"Adult\",\"colors\":[\"brown\"],"
                                + "\"description\":\"A dog\",\"latitude\":-0.18,\"longitude\":-78.48,"
                                + "\"locationAccuracyMeters\":20,\"validUntil\":\""
                                + Instant.now().plusSeconds(86_400).toString()
                                + "\",\"publisherId\":\"" + other + "\"}"))
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isBadRequest());
    }

    @Test
    void ownerCanEditAReport() throws Exception {
        UUID owner = UUID.randomUUID();
        String reportId = createReport(owner, false);

        mockMvc.perform(patch("/api/reports/{id}", reportId)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"description\":\"Updated description\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.description").value("Updated description"));
    }

    @Test
    void createsReportWithoutLocationWhenBrowserGeolocationIsUnavailable() throws Exception {
        UUID owner = UUID.randomUUID();
        String report = "{\"type\":\"FOUND\",\"species\":\"CAT\",\"sex\":\"UNKNOWN\","
                + "\"size\":\"Small\",\"ageRange\":\"Adult\",\"colors\":[\"black\"],"
                + "\"description\":\"A cat reported by a neighbor\","
                + "\"validUntil\":\"" + Instant.now().plusSeconds(86_400) + "\","
                + "\"locality\":\"Quito\"}";

        mockMvc.perform(multipart("/api/reports")
                        .file(jsonPart(report))
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.latitude").doesNotExist())
                .andExpect(jsonPath("$.longitude").doesNotExist())
                .andExpect(jsonPath("$.locationAccuracyMeters").doesNotExist())
                .andExpect(jsonPath("$.locality").value("Quito"));
    }

    @Test
    void createsSightedReportWithThePersistedSightedType() throws Exception {
        UUID owner = UUID.randomUUID();
        String report = "{\"type\":\"SIGHTED\",\"species\":\"DOG\",\"sex\":\"UNKNOWN\","
                + "\"size\":\"Medium\",\"ageRange\":\"Adult\",\"colors\":[\"brown\"],"
                + "\"description\":\"A dog was seen near the park\","
                + "\"validUntil\":\"" + Instant.now().plusSeconds(86_400) + "\"}";

        mockMvc.perform(multipart("/api/reports")
                        .file(jsonPart(report))
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.type").value("SIGHTED"));
    }

    @Test
    void retainsEventsInTheDatabaseOutboxWhileN8nIsDisabled() throws Exception {
        UUID owner = UUID.randomUUID();
        String reportId = createReport(owner, false);

        Integer pendingEvents = jdbc.queryForObject(
                "SELECT count(*) FROM outbox_event WHERE aggregate_id = ? AND published_at IS NULL",
                Integer.class,
                UUID.fromString(reportId));

        assertTrue(pendingEvents != null && pendingEvents > 0);
    }

    @Test
    void enforcesTheAnalysisLimitAcrossDatabaseBackedRequests() {
        UUID subject = UUID.randomUUID();
        for (int request = 0; request < 10; request++) {
            rateLimiter.check(subject);
        }

        ResponseStatusException rejected = assertThrows(ResponseStatusException.class, () -> rateLimiter.check(subject));
        assertEquals(429, rejected.getStatusCode().value());
    }

    private String createReport(UUID owner, boolean addSpoofedOwner) throws Exception {
        String report = "{\"type\":\"LOST\",\"species\":\"DOG\",\"sex\":\"UNKNOWN\","
                + "\"size\":\"Small\",\"ageRange\":\"Adult\",\"colors\":[\"brown\"],"
                + "\"description\":\"Brown dog near the park\",\"latitude\":-0.1807,"
                + "\"longitude\":-78.4678,\"locationAccuracyMeters\":20,"
                + "\"validUntil\":\"" + Instant.now().plusSeconds(86_400) + "\""
                + (addSpoofedOwner ? ",\"publisherId\":\"" + UUID.randomUUID() + "\"" : "") + "}";
        String body = mockMvc.perform(multipart("/api/reports")
                        .file(jsonPart(report))
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                        .andExpect(status().isCreated())
                        .andExpect(jsonPath("$.publisherId").value(owner.toString()))
                        .andReturn()
                        .getResponse()
                        .getContentAsString(StandardCharsets.UTF_8);
        return com.jayway.jsonpath.JsonPath.read(body, "$.id");
    }

    private static MockMultipartFile jsonPart(String content) {
        return new MockMultipartFile("report", "", MediaType.APPLICATION_JSON_VALUE,
                content.getBytes(StandardCharsets.UTF_8));
    }
}
