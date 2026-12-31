package org.huellamap.reports.organization;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.application.port.ImageAnalysisProvider;
import org.huellamap.reports.application.port.ObjectStorage;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.JwtRequestPostProcessor;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.request;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest(properties = {"N8N_ENABLED=false", "spring.kafka.listener.auto-startup=false", "spring.kafka.admin.auto-create=false"})
@AutoConfigureMockMvc
@ExtendWith(OutputCaptureExtension.class)
class OrganizationReportIntegrationTest {
    private static final String PATH = "/api/reports/organization-reports";
    private static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>(
            DockerImageName.parse("postgis/postgis:16-3.4").asCompatibleSubstituteFor("postgres"));

    @DynamicPropertySource
    static void database(DynamicPropertyRegistry registry) {
        POSTGRES.start();
        registry.add("spring.datasource.url", POSTGRES::getJdbcUrl);
        registry.add("spring.datasource.username", POSTGRES::getUsername);
        registry.add("spring.datasource.password", POSTGRES::getPassword);
    }

    @Autowired
    private MockMvc mvc;
    @Autowired
    private JdbcTemplate jdbc;
    @Autowired
    private ObjectMapper json;
    @MockitoBean
    private ObjectStorage storage;
    @MockitoBean
    private ImageAnalysisProvider analysis;
    private final UUID member = UUID.randomUUID();
    private final UUID organization = UUID.randomUUID();

    private static JwtRequestPostProcessor as(UUID account, String... roles) {
        return jwt().jwt(token -> token.subject(account.toString()))
                .authorities(List.of(roles).stream().map(role -> new SimpleGrantedAuthority("ROLE_" + role)).toArray(SimpleGrantedAuthority[]::new));
    }

    /** Keycloak also gives USER to the service accounts. */
    private static JwtRequestPostProcessor service() {
        return as(UUID.randomUUID(), "USER", "ORGANIZATION_SERVICE");
    }

    private String body(String description, String extra) {
        return """
                {"publisherId":"%s","organizationId":"%s","report":{"type":"FOUND","species":"DOG","sex":"UNKNOWN","size":"Mediano",
                 "ageRange":"Adulto","colors":["café"],"description":"%s","breed":null%s}}""".formatted(member, organization, description, extra);
    }

    private ResultActions send(UUID key, String body) throws Exception {
        return mvc.perform(post(PATH).with(service()).header("Idempotency-Key", key).contentType(MediaType.APPLICATION_JSON).content(body));
    }

    private UUID id(ResultActions answer) throws Exception {
        return UUID.fromString(json.readTree(answer.andReturn().getResponse().getContentAsString()).get("id").asText());
    }

    private int count(String table) {
        return jdbc.queryForObject("SELECT count(*) FROM " + table, Integer.class);
    }

    @Test
    void twoHundredRowsSentTwiceAreTwoHundredReportsAndEvents() throws Exception {
        List<UUID> keys = new ArrayList<>();
        var created = new HashSet<UUID>();
        int before = count("reports");
        for (int row = 0; row < 200; row++) {
            keys.add(UUID.randomUUID());
            created.add(id(send(keys.get(row), body("Fila sintética " + row, "")).andExpect(status().isCreated())));
        }
        var repeated = new HashSet<UUID>();
        for (int row = 0; row < 200; row++) {
            repeated.add(id(send(keys.get(row), body("Fila sintética " + row, "")).andExpect(status().isOk())));
        }
        assertThat(created).hasSize(200).isEqualTo(repeated);
        assertThat(count("reports") - before).isEqualTo(200);
        assertThat(jdbc.queryForObject("""
                SELECT count(*) FROM outbox_event WHERE event_type = 'ReportCreated'
                   AND aggregate_id IN (SELECT report_id FROM organization_report WHERE organization_id = ?)
                """, Integer.class, organization)).isEqualTo(200);
    }

    @Test
    void simultaneousCallsCreateOneReport() throws Exception {
        UUID key = UUID.randomUUID();
        List<Callable<Integer>> calls = new ArrayList<>();
        for (int call = 0; call < 8; call++) {
            calls.add(() -> send(key, body("Simultánea", "")).andReturn().getResponse().getStatus());
        }
        List<Integer> answers = new ArrayList<>();
        try (var threads = Executors.newFixedThreadPool(8)) {
            for (var answer : threads.invokeAll(calls)) {
                answers.add(answer.get());
            }
        }
        assertThat(answers).containsOnlyOnce(201).containsOnly(200, 201);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM reports WHERE publisher_id = ?", Integer.class, member)).isEqualTo(1);
    }

    @Test
    void theSameKeyWithOtherContentChangesNothing() throws Exception {
        UUID key = UUID.randomUUID();
        UUID report = id(send(key, body("Original", "")));
        send(key, body("Otro texto", "")).andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("IDEMPOTENCY_KEY_REUSED"));
        send(key, body("Original", "").replace(organization.toString(), UUID.randomUUID().toString())).andExpect(status().isConflict());
        send(key, body("Original", "").replace(member.toString(), UUID.randomUUID().toString())).andExpect(status().isConflict());
        assertThat(jdbc.queryForObject("SELECT description FROM reports WHERE id = ?", String.class, report)).isEqualTo("Original");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM outbox_event WHERE aggregate_id = ?", Integer.class, report)).isEqualTo(1);
    }

    @Test
    void aRetryFindsTheReportAlsoWhenItWasEditedClosedOrExpired() throws Exception {
        UUID key = UUID.randomUUID();
        String body = body("Con fecha corta", ",\"validUntil\":\"" + Instant.now().plusMillis(1500) + "\"");
        UUID report = id(send(key, body).andExpect(status().isCreated()));
        mvc.perform(request(HttpMethod.PATCH, "/api/reports/{id}", report).with(as(member, "USER", "ORGANIZATION"))
                .contentType(MediaType.APPLICATION_JSON).content("{\"size\":\"Grande\"}")).andExpect(status().isOk());
        mvc.perform(post("/api/reports/{id}/close", report).with(as(member, "USER", "ORGANIZATION"))
                .contentType(MediaType.APPLICATION_JSON).content("{\"reason\":\"REUNITED\"}")).andExpect(status().isOk());
        Thread.sleep(1600);
        assertThat(id(send(key, body).andExpect(status().isOk()))).isEqualTo(report);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM outbox_event WHERE aggregate_id = ? AND event_type = 'ReportCreated'",
                Integer.class, report)).isEqualTo(1);
    }

    @Test
    void theMemberOwnsTheReportAndTheOrganizationStaysPrivate(CapturedOutput log) throws Exception {
        UUID report = id(send(UUID.randomUUID(), body("Atribución", "")));
        String answer = mvc.perform(get("/api/reports/{id}", report)).andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        assertThat(answer).doesNotContain(member.toString(), organization.toString());
        String event = jdbc.queryForObject("SELECT payload::text FROM outbox_event WHERE aggregate_id = ?", String.class, report);
        assertThat(event).doesNotContain(member.toString(), organization.toString());
        assertThat(log.getAll()).doesNotContain(member.toString(), organization.toString());
        assertThat(jdbc.queryForObject("SELECT organization_id FROM organization_report WHERE report_id = ?", UUID.class, report)).isEqualTo(organization);
        assertThat(jdbc.queryForMap("SELECT note, actor_id FROM report_status_history WHERE report_id = ?", report))
                .containsEntry("note", OrganizationReportService.NOTE).containsEntry("actor_id", member);
        mvc.perform(get("/api/reports/mine").with(as(member, "USER"))).andExpect(jsonPath("$[0].id").value(report.toString()));
        // Another member of the same organization has no permission over it.
        mvc.perform(post("/api/reports/{id}/close", report).with(as(UUID.randomUUID(), "USER", "ORGANIZATION"))
                .contentType(MediaType.APPLICATION_JSON).content("{\"reason\":\"REUNITED\"}")).andExpect(status().isForbidden());
    }

    @Test
    void onlyTheServiceAccountCreatesAndItCanDoNothingElse() throws Exception {
        UUID report = id(send(UUID.randomUUID(), body("Permisos", "")));
        int before = count("reports");
        mvc.perform(post(PATH).header("Idempotency-Key", UUID.randomUUID()).contentType(MediaType.APPLICATION_JSON).content(body("x", "")))
                .andExpect(status().isUnauthorized());
        for (String role : List.of("USER", "ORGANIZATION", "ADMIN")) {
            mvc.perform(post(PATH).with(as(UUID.randomUUID(), role)).header("Idempotency-Key", UUID.randomUUID())
                    .contentType(MediaType.APPLICATION_JSON).content(body("x", ""))).andExpect(status().isForbidden());
        }
        String[][] others = {{"GET", "/api/reports/mine"}, {"PATCH", "/api/reports/" + report}, {"POST", "/api/reports/" + report + "/close"},
                {"POST", "/api/reports"}, {"POST", "/api/reports/analyze-image"}, {"GET", "/api/reports/" + report + "/images/" + UUID.randomUUID()}};
        for (String[] other : others) {
            mvc.perform(request(HttpMethod.valueOf(other[0]), other[1]).with(service()).contentType(MediaType.APPLICATION_JSON).content("{}"))
                    .andExpect(status().isForbidden());
        }
        assertThat(count("reports")).isEqualTo(before);
        jdbc.update("UPDATE reports SET status = 'CLOSED', closure_reason = 'REUNITED' WHERE id = ?", report);
        mvc.perform(get("/api/reports/{id}", report).with(service())).andExpect(status().isForbidden());
    }

    @Test
    void anInvalidRowSaysTheFieldAndDoesNotUseTheKey() throws Exception {
        UUID key = UUID.randomUUID();
        JsonNode problem = json.readTree(send(key, body("Con error", ",\"latitude\":95,\"validUntil\":\"2020-01-01T00:00:00Z\",\"publishImage\":true"))
                .andExpect(status().isUnprocessableEntity()).andReturn().getResponse().getContentAsString());
        assertThat(problem.get("errors").toString()).contains("{\"field\":\"latitude\",\"code\":\"OUT_OF_RANGE\"}",
                "{\"field\":\"latitude\",\"code\":\"LOCATION_INCOMPLETE\"}", "{\"field\":\"validUntil\",\"code\":\"IN_THE_PAST\"}",
                "{\"field\":\"publishImage\",\"code\":\"NOT_ALLOWED\"}").doesNotContain("95", "2020");
        send(key, body("Corregida", "")).andExpect(status().isCreated());
        send(UUID.randomUUID(), "{\"report\":null}").andExpect(status().isUnprocessableEntity())
                .andExpect(jsonPath("$.errors[0].field").value("publisherId"));
        mvc.perform(post(PATH).with(service()).contentType(MediaType.APPLICATION_JSON).content(body("Sin clave", "")))
                .andExpect(status().isBadRequest());
    }

    @Test
    void thePlaceIsRoundedLikeInANormalReport() throws Exception {
        UUID report = id(send(UUID.randomUUID(), body("Con lugar", ",\"latitude\":-0.180712,\"longitude\":-78.467834,\"locationAccuracyMeters\":5")));
        mvc.perform(get("/api/reports/{id}", report)).andExpect(jsonPath("$.latitude").value(-0.181)).andExpect(jsonPath("$.longitude").value(-78.468));
        assertThat(jdbc.queryForObject("SELECT location_accuracy_meters FROM reports WHERE id = ?", Double.class, report)).isEqualTo(50);
        assertThat(jdbc.queryForObject("SELECT valid_until > now() + interval '29 days' FROM reports WHERE id = ?", Boolean.class, report)).isTrue();
    }
}
