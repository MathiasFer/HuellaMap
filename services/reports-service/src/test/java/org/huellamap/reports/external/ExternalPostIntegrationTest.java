package org.huellamap.reports.external;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.huellamap.reports.api.CreateReportRequest;
import org.huellamap.reports.application.port.ImageAnalysisProvider;
import org.huellamap.reports.application.port.ObjectStorage;
import org.huellamap.reports.domain.ClosureReason;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Sex;
import org.huellamap.reports.domain.Species;
import org.huellamap.reports.external.AssessedPost.Action;
import org.huellamap.reports.external.ExternalPost.State;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageBuilder;
import org.springframework.amqp.rabbit.core.RabbitAdmin;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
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
import org.testcontainers.containers.RabbitMQContainer;
import org.testcontainers.lifecycle.Startables;
import org.testcontainers.utility.DockerImageName;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest(properties = {"N8N_ENABLED=false", "spring.kafka.listener.auto-startup=false", "spring.kafka.admin.auto-create=false",
        "huellamap.external.enabled=true", "huellamap.external.queue=test.reports.work", "huellamap.external.retry-route=test:retry",
        "huellamap.external.dead-letter-route=test:dead", "huellamap.external.auto-publish-allowed=true"})
@AutoConfigureMockMvc
class ExternalPostIntegrationTest {
    private static final String PATH = "/api/reports/admin/external-posts";
    private static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>(
            DockerImageName.parse("postgis/postgis:16-3.4").asCompatibleSubstituteFor("postgres"));
    private static final RabbitMQContainer RABBIT = new RabbitMQContainer("rabbitmq:4.1-management-alpine");

    @DynamicPropertySource
    static void infrastructure(DynamicPropertyRegistry registry) {
        Startables.deepStart(POSTGRES, RABBIT).join();
        registry.add("spring.datasource.url", POSTGRES::getJdbcUrl);
        registry.add("spring.datasource.username", POSTGRES::getUsername);
        registry.add("spring.datasource.password", POSTGRES::getPassword);
        registry.add("spring.rabbitmq.addresses", RABBIT::getAmqpUrl);
        // HM-53 owns the queues, so the service does not declare them.
        var connection = new org.springframework.amqp.rabbit.connection.CachingConnectionFactory(java.net.URI.create(RABBIT.getAmqpUrl()));
        var broker = new RabbitAdmin(connection);
        var exchange = new org.springframework.amqp.core.DirectExchange("test");
        broker.declareExchange(exchange);
        for (String name : List.of("work", "retry", "dead")) {
            var queue = new org.springframework.amqp.core.Queue("test.reports." + name);
            broker.declareQueue(queue);
            broker.declareBinding(org.springframework.amqp.core.BindingBuilder.bind(queue).to(exchange).with(name));
        }
        connection.destroy();
    }

    @Autowired
    private MockMvc mvc;
    @Autowired
    private JdbcTemplate jdbc;
    @Autowired
    private ObjectMapper json;
    @Autowired
    private RabbitTemplate rabbit;
    @Autowired
    private AssessedPostReader reader;
    @Autowired
    private ExternalPostService posts;
    @Autowired
    private ReportRepository reports;
    @MockitoBean
    private ObjectStorage storage;
    @MockitoBean
    private ImageAnalysisProvider analysis;
    private final UUID admin = UUID.randomUUID();
    private final UUID id = UUID.randomUUID();

    @BeforeEach
    @AfterEach
    void disabled() {
        posts.autoPublish(false, admin);
    }

    private boolean receive(AssessedPosts message) throws Exception {
        return posts.receive(reader.read(message.bytes()));
    }

    private UUID nativeReport(ReportType type) {
        return reports.create(UUID.randomUUID(), new CreateReportRequest(type, Species.DOG, Sex.UNKNOWN, "Mediano", "Adulto", null,
                List.of("café"), "Reporte sintético de una persona", null, null, null, null, "Quito", false), List.of(),
                Instant.now().plus(Duration.ofDays(5))).id();
    }

    private static JwtRequestPostProcessor as(String role, UUID account) {
        return jwt().jwt(token -> token.subject(account.toString())).authorities(new SimpleGrantedAuthority("ROLE_" + role));
    }

    private ResultActions decide(UUID post, int revision, String action, String extra) throws Exception {
        return mvc.perform(post(PATH + "/{id}/decisions", post).with(as("ADMIN", admin)).contentType(MediaType.APPLICATION_JSON)
                .content("{\"action\":\"" + action + "\",\"revision\":" + revision + ",\"note\":\"Motivo de prueba\"" + extra + "}"));
    }

    private JsonNode createdEvent(UUID report) throws Exception {
        return json.readTree(jdbc.queryForObject("SELECT payload::text FROM outbox_event WHERE aggregate_id = ? AND event_type = 'ReportCreated'",
                String.class, report));
    }

    @Test
    void whileDisabledItOnlyRemembersWhatItWouldHaveDone() throws Exception {
        assertThat(receive(AssessedPosts.post(id).recommend("PUBLISH"))).isTrue();
        ExternalPost post = posts.get(id);
        assertThat(post.state()).isEqualTo(State.PENDING);
        assertThat(post.policyAction()).isEqualTo(Action.PUBLISH);
        assertThat(post.reportId()).isNull();
        assertThat(post.needsReview()).as("only the exceptional cases are for a person").isFalse();
        mvc.perform(get(PATH).param("size", "50").with(as("ADMIN", admin))).andExpect(status().isOk())
                .andExpect(jsonPath("$[?(@.postId == '" + id + "')]").isEmpty());
        mvc.perform(get(PATH + "/evaluation").with(as("ADMIN", admin))).andExpect(status().isOk())
                .andExpect(jsonPath("$[0].policyVersion").value(PublicationPolicy.VERSION));
    }

    @Test
    void repeatedAndSimultaneousMessagesCreateOneReport() throws Exception {
        posts.autoPublish(true, admin);
        byte[] body = AssessedPosts.post(id).recommend("PUBLISH").bytes();
        List<Callable<Boolean>> calls = new ArrayList<>();
        for (int call = 0; call < 8; call++) {
            calls.add(() -> posts.receive(reader.read(body)));
        }
        int stored = 0;
        try (var threads = Executors.newFixedThreadPool(8)) {
            for (var result : threads.invokeAll(calls)) {
                stored += result.get() ? 1 : 0;
            }
        }
        assertThat(stored).isEqualTo(1);
        UUID report = posts.get(id).reportId();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM external_report WHERE post_id = ?", Integer.class, id)).isEqualTo(1);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM outbox_event WHERE aggregate_id = ?", Integer.class, report)).isEqualTo(1);
        JsonNode event = createdEvent(report);
        assertThat(event.at("/origin/kind").asText()).isEqualTo("EXTERNAL");
        assertThat(event.at("/origin/postId").asText()).isEqualTo(id.toString());
        assertThat(event.at("/report/sex").asText()).isEqualTo("UNKNOWN");
        mvc.perform(get("/api/reports/{id}", report)).andExpect(status().isOk())
                .andExpect(jsonPath("$.origin.external").value(true))
                .andExpect(jsonPath("$.origin.sources[0].platform").value("FACEBOOK"))
                .andExpect(jsonPath("$.origin.sources[0].url").value("https://www.facebook.com/groups/ejemplo/posts/" + id))
                .andExpect(jsonPath("$.ageRange").value("No especificado"))
                .andExpect(jsonPath("$.images").isEmpty()).andExpect(jsonPath("$.publisherId").doesNotExist());
        mvc.perform(post("/api/reports/{id}/close", report).with(as("USER", UUID.randomUUID())).contentType(MediaType.APPLICATION_JSON)
                .content("{\"reason\":\"REUNITED\"}")).andExpect(status().isForbidden());
        assertThat(posts.get(id).decisions()).singleElement().satisfies(decision -> assertThat(decision.automatic()).isTrue());
    }

    @Test
    void automaticPublicationNeedsReportsAndDeduplicationToAgree() throws Exception {
        posts.autoPublish(true, admin);
        receive(AssessedPosts.post(id)); // Deduplication says REVIEW and that it would be eligible
        assertThat(posts.get(id).state()).isEqualTo(State.PENDING);
        UUID other = UUID.randomUUID();
        receive(AssessedPosts.post(other).recommend("PUBLISH").set("/payload/post/animal/type/confidence", "0.4"));
        assertThat(posts.get(other)).satisfies(post -> {
            assertThat(post.state()).isEqualTo(State.PENDING);
            assertThat(post.needsReview()).isTrue();
        });
    }

    @Test
    void onlyAHigherRevisionReplacesThePreviousOne() throws Exception {
        assertThat(receive(AssessedPosts.post(id).revision(2))).isTrue();
        assertThat(receive(AssessedPosts.post(id).revision(2).set("/payload/post/animal/size/value", "\"grande\""))).isFalse();
        assertThat(receive(AssessedPosts.post(id).revision(1).set("/payload/post/animal/size/value", "\"grande\""))).isFalse();
        assertThat(posts.get(id).proposal().size()).isEqualTo("mediano");
        assertThat(receive(AssessedPosts.post(id).revision(3).set("/payload/post/animal/size/value", "\"grande\""))).isTrue();
        assertThat(posts.get(id).proposal().size()).isEqualTo("grande");
    }

    @Test
    void aDuplicateAddsItsSourceOnceAndCreatesNoReport() throws Exception {
        posts.autoPublish(true, admin);
        UUID report = nativeReport(ReportType.LOST);
        int before = jdbc.queryForObject("SELECT count(*) FROM reports", Integer.class);
        receive(AssessedPosts.post(id).duplicateOf(report.toString()).recommend("ADD_SOURCE"));
        assertThat(posts.get(id).state()).isEqualTo(State.SOURCE_ADDED);
        UUID again = UUID.randomUUID();
        receive(AssessedPosts.post(again).duplicateOf(report.toString()).recommend("ADD_SOURCE")
                .set("/payload/sources/0/url", "\"https://www.facebook.com/groups/ejemplo/posts/" + id + '"'));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM report_source WHERE report_id = ?", Integer.class, report)).isEqualTo(1);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM reports", Integer.class)).isEqualTo(before);
        mvc.perform(get("/api/reports/{id}", report)).andExpect(jsonPath("$.origin.external").value(false))
                .andExpect(jsonPath("$.origin.sources.length()").value(1));
        assertThat(createdEvent(report).has("origin")).isFalse();
    }

    @Test
    void aClosedDifferentOrContradictoryReportSendsTheDuplicateToReview() throws Exception {
        posts.autoPublish(true, admin);
        UUID closed = nativeReport(ReportType.LOST);
        reports.close(closed, admin, ClosureReason.REUNITED, null);
        UUID found = nativeReport(ReportType.FOUND);
        UUID open = nativeReport(ReportType.LOST);
        List<AssessedPosts> messages = List.of(AssessedPosts.post(UUID.randomUUID()).duplicateOf(closed.toString()),
                AssessedPosts.post(UUID.randomUUID()).duplicateOf(found.toString()),
                AssessedPosts.post(UUID.randomUUID()).duplicateOf(UUID.randomUUID().toString()),
                AssessedPosts.post(UUID.randomUUID()).duplicateOf(open.toString()).set("/payload/matches/0/conflicts", "[\"status\"]"));
        for (AssessedPosts message : messages) {
            AssessedPost post = reader.read(message.recommend("ADD_SOURCE").bytes());
            posts.receive(post);
            assertThat(posts.get(post.postId())).satisfies(stored -> {
                assertThat(stored.state()).isEqualTo(State.PENDING);
                assertThat(stored.needsReview()).isTrue();
            });
        }
        assertThat(jdbc.queryForObject("SELECT count(*) FROM report_source WHERE report_id IN (?, ?, ?)", Integer.class, closed, found, open)).isZero();
    }

    @Test
    void aRelatedCaseIsItsOwnReportAndIsLinked() throws Exception {
        posts.autoPublish(true, admin);
        UUID lost = nativeReport(ReportType.LOST);
        receive(AssessedPosts.post(id).match(lost.toString(), "RELATED").recommend("PUBLISH").set("/payload/post/animal/type/value", "\"FOUND\""));
        UUID report = posts.get(id).reportId();
        assertThat(report).isNotNull().isNotEqualTo(lost);
        assertThat(jdbc.queryForList("SELECT related_id FROM related_report WHERE report_id = ?", UUID.class, report)).containsExactly(lost);
        assertThat(reports.findById(lost).orElseThrow().status().name()).isEqualTo("PUBLISHED");
    }

    @Test
    void aPersonWhoReportsTheSameCaseOnlyCausesAReview() throws Exception {
        posts.autoPublish(true, admin);
        receive(AssessedPosts.post(id).recommend("PUBLISH"));
        UUID report = posts.get(id).reportId();
        UUID person = nativeReport(ReportType.LOST);
        receive(AssessedPosts.post(id).revision(2).match(person.toString(), "PROBABLE_DUPLICATE").set("/payload/reasons", "[\"native_report_arrived\"]"));
        ExternalPost post = posts.get(id);
        assertThat(post.state()).isEqualTo(State.PUBLISHED);
        assertThat(post.needsReview()).isTrue();
        assertThat(post.reportId()).isEqualTo(report);
        decide(id, 2, "KEEP", "").andExpect(status().isOk()).andExpect(jsonPath("$.needsReview").value(false));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM reports WHERE id IN (?, ?) AND status = 'PUBLISHED'", Integer.class, report, person)).isEqualTo(2);
    }

    @Test
    void onlyAnAdministratorReadsAndDecides() throws Exception {
        receive(AssessedPosts.post(id));
        for (String path : List.of("", "/" + id, "/settings", "/evaluation")) {
            mvc.perform(get(PATH + path)).andExpect(status().isUnauthorized());
            for (String role : List.of("USER", "ORGANIZATION")) {
                mvc.perform(get(PATH + path).with(as(role, UUID.randomUUID()))).andExpect(status().isForbidden());
            }
        }
        for (String role : List.of("USER", "ORGANIZATION")) {
            mvc.perform(post(PATH + "/{id}/decisions", id).with(as(role, UUID.randomUUID())).contentType(MediaType.APPLICATION_JSON)
                    .content("{\"action\":\"PUBLISH\",\"revision\":1,\"note\":\"x\"}")).andExpect(status().isForbidden());
            mvc.perform(put(PATH + "/settings").with(as(role, UUID.randomUUID())).contentType(MediaType.APPLICATION_JSON)
                    .content("{\"autoPublish\":true}")).andExpect(status().isForbidden());
        }
        assertThat(posts.settings().autoPublish()).isFalse();
    }

    @Test
    void anAdministratorCorrectsAndPublishesAnExceptionalCase() throws Exception {
        receive(AssessedPosts.post(id).revision(4).set("/payload/post/animal/description/value", "\"Escribir a ana@example.test\"")
                .set("/payload/location", "null"));
        assertThat(posts.get(id).needsReview()).isTrue();
        decide(id, 3, "PUBLISH", "").andExpect(status().isConflict());
        decide(id, 4, "PUBLISH", "").andExpect(status().isUnprocessableEntity());
        assertThat(jdbc.queryForObject("SELECT count(*) FROM external_report WHERE post_id = ?", Integer.class, id)).isZero();
        mvc.perform(post(PATH + "/{id}/decisions", id).with(as("ADMIN", admin)).contentType(MediaType.APPLICATION_JSON)
                .content("{\"action\":\"PUBLISH\",\"revision\":4}")).andExpect(status().isBadRequest());
        decide(id, 4, "PUBLISH", ",\"changes\":{\"description\":\"Perro café con collar rojo\"}").andExpect(status().isOk())
                .andExpect(jsonPath("$.state").value("PUBLISHED")).andExpect(jsonPath("$.decisions[0].actorId").value(admin.toString()))
                .andExpect(jsonPath("$.decisions[0].note").value("Motivo de prueba")).andExpect(jsonPath("$.decisions[0].automatic").value(false));
        UUID report = posts.get(id).reportId();
        assertThat(reports.findById(report).orElseThrow().latitude()).as("an unknown place is not invented").isNull();
        decide(id, 4, "PUBLISH", "").andExpect(status().isConflict());
        UUID other = nativeReport(ReportType.SIGHTED);
        decide(id, 4, "LINK", ",\"reportId\":\"" + other + "\"").andExpect(status().isOk());
        assertThat(jdbc.queryForList("SELECT related_id FROM related_report WHERE report_id = ?", UUID.class, report)).containsExactly(other);
    }

    @Test
    void aWithdrawnPostLosesItsContentAndIsNeverPublishedAgain() throws Exception {
        posts.autoPublish(true, admin);
        receive(AssessedPosts.post(id).recommend("PUBLISH"));
        UUID report = posts.get(id).reportId();
        decide(id, 1, "WITHDRAW", "").andExpect(status().isOk()).andExpect(jsonPath("$.state").value("WITHDRAWN"))
                .andExpect(jsonPath("$.proposal").doesNotExist()).andExpect(jsonPath("$.sources").isEmpty());
        mvc.perform(get("/api/reports/{id}", report)).andExpect(status().isForbidden());
        assertThat(jdbc.queryForObject("SELECT status FROM reports WHERE id = ?", String.class, report)).isEqualTo("REMOVED");
        receive(AssessedPosts.post(id).revision(2).recommend("PUBLISH"));
        assertThat(posts.get(id)).satisfies(post -> {
            assertThat(post.state()).isEqualTo(State.WITHDRAWN);
            assertThat(post.proposal()).isNull();
        });
        assertThat(jdbc.queryForObject("SELECT count(*) FROM external_report WHERE post_id = ?", Integer.class, id)).isEqualTo(1);
    }

    @Test
    void withdrawingASourceKeepsTheReportOfThePerson() throws Exception {
        UUID report = nativeReport(ReportType.LOST);
        receive(AssessedPosts.post(id).duplicateOf(report.toString()));
        decide(id, 1, "ADD_SOURCE", "").andExpect(status().isOk());
        decide(id, 1, "WITHDRAW", "").andExpect(status().isOk());
        mvc.perform(get("/api/reports/{id}", report)).andExpect(status().isOk()).andExpect(jsonPath("$.origin").doesNotExist());
        UUID rejected = UUID.randomUUID();
        receive(AssessedPosts.post(rejected));
        decide(rejected, 1, "REJECT", "").andExpect(jsonPath("$.state").value("REJECTED"));
        posts.autoPublish(true, admin);
        receive(AssessedPosts.post(rejected).revision(2).recommend("PUBLISH"));
        assertThat(posts.get(rejected).state()).isEqualTo(State.REJECTED);
    }

    @Test
    void messagesArriveByRabbitAndTheInvalidOnesGoToTheDeadLetterQueue() throws Exception {
        rabbit.send("test", "work", MessageBuilder.withBody(AssessedPosts.post(id).bytes()).setMessageId("valid").build());
        long limit = System.nanoTime() + Duration.ofSeconds(15).toNanos();
        while (jdbc.queryForObject("SELECT count(*) FROM external_post WHERE post_id = ?", Integer.class, id) == 0) {
            assertThat(System.nanoTime()).as("the message is stored").isLessThan(limit);
            Thread.sleep(50);
        }
        rabbit.send("test", "work", MessageBuilder.withBody("{\"payload\":\"secreto\"}".getBytes()).setMessageId("invalid")
                .setHeader("idempotency-key", "k").build());
        Message dead = rabbit.receive("test.reports.dead", 15_000);
        assertThat(dead).isNotNull();
        assertThat(dead.getMessageProperties().getMessageId()).isEqualTo("invalid");
        assertThat(dead.getMessageProperties().<String>getHeader("idempotency-key")).isEqualTo("k");
        assertThat(dead.getMessageProperties().<String>getHeader("x-failure-reason")).startsWith("invalid_message").doesNotContain("secreto");
    }
}
