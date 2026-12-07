package org.huellamap.reports;

import org.huellamap.reports.application.port.ObjectStorage;
import org.huellamap.reports.application.port.ImageAnalysisProvider;
import org.huellamap.reports.api.ImageAnalysisResponse;
import org.huellamap.reports.application.AnalysisRateLimiter;
import org.springframework.jdbc.core.JdbcTemplate;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.http.HttpMethod;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.huellamap.reports.application.PublicPhotoAccess;
import java.net.URI;
import java.time.Duration;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.request;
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

    @MockitoBean
    ImageAnalysisProvider analysisProvider;

    @BeforeEach
    void setUp() {
        when(storage.put(any(byte[].class), anyString())).thenAnswer(call -> "report-images/" + UUID.randomUUID());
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
    void appliesConfiguredDefaultExpirationWhenDeadlineIsOmitted() throws Exception {
        UUID owner = UUID.randomUUID();
        String report = "{\"type\":\"ADOPTION\",\"species\":\"CAT\",\"sex\":\"FEMALE\","
                + "\"size\":\"Small\",\"ageRange\":\"Young\",\"colors\":[\"white\"],"
                + "\"description\":\"A cat looking for a home\"}";

        String body = mockMvc.perform(multipart("/api/reports")
                        .file(jsonPart(report))
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.validUntil").exists())
                .andReturn()
                .getResponse()
                .getContentAsString(StandardCharsets.UTF_8);

        Instant validUntil = Instant.parse(com.jayway.jsonpath.JsonPath.read(body, "$.validUntil"));
        Instant expected = Instant.now().plus(Duration.ofDays(30));
        assertTrue(Duration.between(validUntil, expected).abs().toMinutes() < 5);
    }

    @Test
    void ownerCanClearStoredCoordinatesWhenAddressChangesWithoutANewPoint() throws Exception {
        UUID owner = UUID.randomUUID();
        String reportId = createReport(owner, false);

        mockMvc.perform(patch("/api/reports/{id}", reportId)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"locality\":\"Centro histórico\",\"clearCoordinates\":true}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.latitude").doesNotExist())
                .andExpect(jsonPath("$.longitude").doesNotExist())
                .andExpect(jsonPath("$.locationAccuracyMeters").doesNotExist())
                .andExpect(jsonPath("$.locality").value("Centro histórico"));

        mockMvc.perform(patch("/api/reports/{id}", reportId)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"clearCoordinates\":true,\"latitude\":-0.2,\"longitude\":-78.5,"
                                + "\"locationAccuracyMeters\":20}"))
                .andExpect(status().isBadRequest());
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

    @ParameterizedTest
    @CsvSource({
            "ANON, LIST, PUBLIC, 200",
            "ANON, DETAIL, PUBLIC, 200",
            "OTHER, DETAIL, PUBLIC, 200",
            "OWNER, DETAIL, PUBLIC, 200",
            "ANON, CREATE, PUBLIC, 401",
            "ANON, UPDATE, PUBLIC, 401",
            "ANON, CLOSE, PUBLIC, 401",
            "OTHER, UPDATE, PUBLIC, 403",
            "OTHER, CLOSE, PUBLIC, 403",
            "OWNER, UPDATE, PUBLIC, 200",
            "OWNER, CLOSE, PUBLIC, 200",
            "ADMIN, UPDATE, PUBLIC, 200",
            "ANON, DETAIL, CLOSED, 403",
            "OTHER, DETAIL, EXPIRED, 403",
            "OWNER, DETAIL, CLOSED, 200",
            "OWNER, DETAIL, EXPIRED, 200",
            "ANON, IMAGE, PUBLIC, 401",
            "OTHER, IMAGE, PUBLIC, 403",
            "OWNER, IMAGE, CLOSED, 200",
            "ADMIN, IMAGE, CLOSED, 200",
            "ANON, SIGN, PUBLIC, 200",
            "OTHER, SIGN, PUBLIC, 200",
            "ANON, SIGN, PRIVATE_IMAGE, 404",
            "ANON, SIGN, CLOSED, 404",
            "ANON, SIGN, EXPIRED, 404",
            "ANON, SIGN, CROSS_REPORT, 404",
            "ANON, SIGN, UNKNOWN, 404",
            "ANON, DETAIL, UNKNOWN, 404",
            "OWNER, IMAGE, UNKNOWN, 404",
            "OWNER, CLOSE, UNKNOWN, 404"
    })
    void reportAuthorization(String actor, String operation, String visibility, int expected) throws Exception {
        UUID owner = UUID.randomUUID();
        String report = createReport(owner, false);
        UUID image = UUID.randomUUID();
        String key = "report-images/" + UUID.randomUUID();
        // Omitting public_display also exercises the migration default for historical rows.
        jdbc.update("""
                INSERT INTO report_images (id, report_id, object_key, content_type, size_bytes)
                VALUES (?, ?::uuid, ?, 'image/png', 3)
                """, image, report, key);
        if (!visibility.equals("PRIVATE_IMAGE")) {
            jdbc.update("UPDATE report_images SET public_display = true WHERE id = ?", image);
        }
        switch (visibility) {
            case "CLOSED" -> jdbc.update("UPDATE reports SET status = 'CLOSED', closure_reason = 'REUNITED' WHERE id = ?::uuid", report);
            case "EXPIRED" -> jdbc.update("UPDATE reports SET created_at = now() - interval '2 days', valid_until = now() - interval '1 minute' WHERE id = ?::uuid", report);
            case "CROSS_REPORT" -> report = createReport(owner, false);
            case "UNKNOWN" -> report = UUID.randomUUID().toString();
            default -> { }
        }
        String detail = "/api/reports/" + report;
        String photo = detail + "/images/" + image;
        var call = switch (operation) {
            case "LIST" -> get("/api/reports");
            case "DETAIL" -> get(detail);
            case "CREATE" -> multipart("/api/reports");
            case "UPDATE" -> request(HttpMethod.PATCH, detail).contentType(MediaType.APPLICATION_JSON)
                    .content("{\"description\":\"Updated\"}");
            case "CLOSE" -> request(HttpMethod.POST, detail + "/close").contentType(MediaType.APPLICATION_JSON)
                    .content("{\"reason\":\"REUNITED\"}");
            case "IMAGE" -> get(photo);
            case "SIGN" -> get(photo + "/public-url");
            default -> throw new IllegalArgumentException(operation);
        };
        if (!actor.equals("ANON")) {
            UUID subject = actor.equals("OWNER") ? owner : UUID.randomUUID();
            call.with(jwt().jwt(token -> token.subject(subject.toString()))
                    .authorities(new SimpleGrantedAuthority(actor.equals("ADMIN") ? "ROLE_ADMIN" : "ROLE_USER")));
        }
        when(storage.get(key)).thenReturn(new byte[]{1, 2, 3});
        when(storage.signGet(eq(key), eq(Duration.ofSeconds(900)))).thenReturn(
                new PublicPhotoAccess(URI.create("https://example.invalid/photo"), Instant.now().plusSeconds(900)));
        var result = mockMvc.perform(call).andExpect(status().is(expected));
        if (operation.equals("SIGN") && expected == 200) {
            verify(storage).signGet(key, Duration.ofSeconds(900));
            result.andExpect(jsonPath("$.expiresAt").exists())
                    .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.header()
                            .string("Cache-Control", "no-store"));
        } else {
            verify(storage, never()).signGet(anyString(), any());
        }
    }

    @ParameterizedTest
    @CsvSource({"false, 0", "true, 1"})
    void imagePublicationRequiresExplicitOwnerConsent(boolean consent, int expectedPublicImages) throws Exception {
        UUID owner = UUID.randomUUID();
        String report = """
                {"type":"LOST","species":"DOG","sex":"UNKNOWN","size":"Small","ageRange":"Adult",
                 "colors":["brown"],"description":"Photo consent test","validUntil":"%s"%s}
                """.formatted(Instant.now().plusSeconds(3600), consent ? ",\"publishImage\":true" : "");
        byte[] png = java.util.Base64.getDecoder().decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGOoBwAAgQCA05RTSgAAAABJRU5ErkJggg==");
        var call = multipart("/api/reports").file(jsonPart(report))
                .file(new MockMultipartFile("image", "consent.png", "image/png", png))
                .with(jwt().jwt(token -> token.subject(owner.toString())));
        String body = mockMvc.perform(call).andExpect(status().isCreated())
                .andExpect(jsonPath("$.images[0].publicDisplay").value(consent))
                .andReturn().getResponse().getContentAsString();
        String id = com.jayway.jsonpath.JsonPath.read(body, "$.id");
        mockMvc.perform(get("/api/reports/{id}", id))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.images.length()").value(expectedPublicImages));
        if (consent) {
            mockMvc.perform(multipart("/api/reports").file(jsonPart(report))
                            .with(jwt().jwt(token -> token.subject(owner.toString()))))
                    .andExpect(status().isBadRequest());
        }
    }

    @Test
    void publicProjectionRoundsHistoricalCoordinatesAndHidesPrivateFields() throws Exception {
        UUID owner = UUID.randomUUID();
        String id = createReport(owner, false);
        jdbc.update("""
                UPDATE reports SET location = ST_SetSRID(ST_MakePoint(-78.467812, -0.180712), 4326)::geography
                WHERE id = ?::uuid
                """, id);
        UUID image = UUID.randomUUID();
        jdbc.update("""
                INSERT INTO report_images (id, report_id, object_key, content_type, size_bytes)
                VALUES (?, ?::uuid, 'report-images/historical', 'image/png', 3)
                """, image, id);
        mockMvc.perform(get("/api/reports/{id}", id))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.latitude").value(-0.181))
                .andExpect(jsonPath("$.longitude").value(-78.468))
                .andExpect(jsonPath("$.locationAccuracyMeters").doesNotExist())
                .andExpect(jsonPath("$.publisherId").doesNotExist())
                .andExpect(jsonPath("$.email").doesNotExist())
                .andExpect(jsonPath("$.subject").doesNotExist())
                .andExpect(jsonPath("$.images").isEmpty());
        jdbc.update("UPDATE report_images SET public_display = true WHERE id = ?", image);
        mockMvc.perform(get("/api/reports/{id}", id))
                .andExpect(jsonPath("$.images[0].id").value(image.toString()))
                .andExpect(jsonPath("$.images[0].objectKey").doesNotExist())
                .andExpect(jsonPath("$.images[0].sizeBytes").doesNotExist())
                .andExpect(jsonPath("$.images[0].publicDisplay").doesNotExist());
    }

    @Test
    void publicSignatureIsCappedByReportExpiryAndClientCannotSupplyAnObjectReference() throws Exception {
        String report = createReport(UUID.randomUUID(), false);
        Instant deadline = Instant.now().plusSeconds(80);
        jdbc.update("UPDATE reports SET valid_until = ? WHERE id = ?::uuid",
                java.sql.Timestamp.from(deadline), report);
        UUID image = UUID.randomUUID();
        String key = "report-images/" + UUID.randomUUID();
        jdbc.update("""
                INSERT INTO report_images (id, report_id, object_key, content_type, size_bytes, public_display)
                VALUES (?, ?::uuid, ?, 'image/png', 3, true)
                """, image, report, key);
        when(storage.signGet(eq(key), any(Duration.class))).thenAnswer(call -> {
            Duration duration = call.getArgument(1);
            assertTrue(duration.toSeconds() > 0 && duration.toSeconds() <= 80);
            return new PublicPhotoAccess(URI.create("https://example.invalid/photo"), deadline.minusSeconds(1));
        });
        mockMvc.perform(get("/api/reports/{id}/images/{image}/public-url", report, image)
                        .param("objectKey", "report-images/other"))
                .andExpect(status().isBadRequest());
        verify(storage, never()).signGet(anyString(), any());
        mockMvc.perform(get("/api/reports/{id}/images/{image}/public-url", report, image))
                .andExpect(status().isOk());
        verify(storage).signGet(eq(key), any(Duration.class));
        verify(storage, never()).signGet(eq("report-images/other"), any());
        when(storage.signGet(eq(key), any(Duration.class))).thenReturn(
                new PublicPhotoAccess(URI.create("https://example.invalid/photo"), deadline.plusSeconds(1)));
        mockMvc.perform(get("/api/reports/{id}/images/{image}/public-url", report, image))
                .andExpect(status().isNotFound());
    }

    @Test
    void imageAnalysisRequiresAuthenticationAndManualCreationWorksWithoutGroq() throws Exception {
        UUID owner = UUID.randomUUID();
        MockMultipartFile image = analysisImage();
        mockMvc.perform(multipart("/api/reports/analyze-image").file(image))
                .andExpect(status().isUnauthorized());
        mockMvc.perform(multipart("/api/reports/analyze-image").file(image)
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isServiceUnavailable());
        assertTrue(!createReport(owner, false).isBlank());
    }

    @Test
    void analysisReturnsSpanishSuggestionsForAnAuthenticatedCallerAndEnforcesItsOwnQuota() throws Exception {
        UUID owner = UUID.randomUUID();
        when(analysisProvider.available()).thenReturn(true);
        when(analysisProvider.analyze(any(), any())).thenReturn(new ImageAnalysisResponse(
                true, "CAT", null, "Siamés", null, "UNKNOWN", java.util.List.of("blanco"),
                "Gato de pelaje blanco.", 0.8, true));
        mockMvc.perform(multipart("/api/reports/analyze-image").file(analysisImage())
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isOk()).andExpect(jsonPath("$.animalPresent").value(true))
                .andExpect(jsonPath("$.description").value("Gato de pelaje blanco."));
        for (int count = 1; count < 10; count++) {
            rateLimiter.check(owner);
        }
        mockMvc.perform(multipart("/api/reports/analyze-image").file(analysisImage())
                        .with(jwt().jwt(token -> token.subject(owner.toString()))))
                .andExpect(status().isTooManyRequests());
        verify(analysisProvider).analyze(any(), any());
    }

    private static MockMultipartFile analysisImage() {
        byte[] png = java.util.Base64.getDecoder().decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGOoBwAAgQCA05RTSgAAAABJRU5ErkJggg==");
        return new MockMultipartFile("image", "analysis.png", "image/png", png);
    }

    @Test
    void ownerCanSetEditAndClearOptionalBreedWithPublicSerialization() throws Exception {
        UUID owner = UUID.randomUUID();
        String withBreed = createReport(owner, false, ",\"breed\":\" Labrador retriever \"");
        String withoutBreed = createReport(owner, false);

        mockMvc.perform(get("/api/reports/{id}", withoutBreed))
                .andExpect(status().isOk()).andExpect(jsonPath("$.breed").doesNotExist());
        mockMvc.perform(get("/api/reports/{id}", withBreed))
                .andExpect(status().isOk()).andExpect(jsonPath("$.breed").value("Labrador retriever"))
                .andExpect(jsonPath("$.publisherId").doesNotExist());
        assertEquals("Labrador retriever", jdbc.queryForObject(
                "SELECT breed FROM reports WHERE id = ?", String.class, UUID.fromString(withBreed)));

        mockMvc.perform(patch("/api/reports/{id}", withBreed)
                        .with(jwt().jwt(token -> token.subject(UUID.randomUUID().toString())))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"breed\":\"Mestizo\"}"))
                .andExpect(status().isForbidden());
        mockMvc.perform(patch("/api/reports/{id}", withBreed)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"breed\":\"Mestizo\"}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.breed").value("Mestizo"));
        mockMvc.perform(patch("/api/reports/{id}", withBreed)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"description\":\"Texto actualizado\"}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.breed").value("Mestizo"));
        mockMvc.perform(patch("/api/reports/{id}", withBreed)
                        .with(jwt().jwt(token -> token.subject(owner.toString())))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"breed\":\"\"}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.breed").doesNotExist());
        assertEquals(null, jdbc.queryForObject("SELECT breed FROM reports WHERE id = ?", String.class,
                UUID.fromString(withBreed)));
    }

    private String createReport(UUID owner, boolean addSpoofedOwner) throws Exception {
        return createReport(owner, addSpoofedOwner, "");
    }

    private String createReport(UUID owner, boolean addSpoofedOwner, String extraFields) throws Exception {
        String report = "{\"type\":\"LOST\",\"species\":\"DOG\",\"sex\":\"UNKNOWN\","
                + "\"size\":\"Small\",\"ageRange\":\"Adult\",\"colors\":[\"brown\"],"
                + "\"description\":\"Brown dog near the park\",\"latitude\":-0.1807,"
                + "\"longitude\":-78.4678,\"locationAccuracyMeters\":20,"
                + "\"validUntil\":\"" + Instant.now().plusSeconds(86_400) + "\""
                + (addSpoofedOwner ? ",\"publisherId\":\"" + UUID.randomUUID() + "\"" : "") + extraFields + "}";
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
