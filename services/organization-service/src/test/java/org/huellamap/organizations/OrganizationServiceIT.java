package org.huellamap.organizations;

import com.fasterxml.jackson.databind.JsonNode;
import com.networknt.schema.JsonSchemaFactory;
import com.networknt.schema.SpecVersion;
import org.huellamap.organizations.adapter.in.work.WorkScheduler;
import org.huellamap.organizations.application.BatchService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageProperties;
import org.springframework.amqp.core.QueueBuilder;
import org.springframework.amqp.rabbit.core.RabbitAdmin;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.amqp.rabbit.listener.RabbitListenerEndpointRegistry;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.util.LinkedMultiValueMap;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.containers.RabbitMQContainer;
import org.testcontainers.lifecycle.Startables;
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Client;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.IntStream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

/** The whole service through its API, with real PostgreSQL, RabbitMQ and S3 (Moto), and signed tokens. */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "huellamap.organizations.batches.enabled=true",
        "management.prometheus.metrics.export.enabled=true",
        "management.endpoints.web.exposure.include=health,info,metrics,prometheus",
        "huellamap.organizations.batches.exchange=test.work",
        "huellamap.organizations.batches.queue=test.organization.work",
        "huellamap.organizations.webhooks.allow-private-targets=true",
        "huellamap.organizations.quotas.exports-per-day=2",
        "huellamap.organizations.quotas.rows-per-day=250",
        "huellamap.organizations.work.first-retry=200ms",
        "huellamap.organizations.work.max-failures=3",
        "huellamap.organizations.work.poll=200ms",
        "huellamap.organizations.web-url=https://web.example"})
class OrganizationServiceIT {
    private static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>("postgres:16-alpine");
    private static final RabbitMQContainer RABBIT = new RabbitMQContainer("rabbitmq:4.1-management-alpine");
    private static final GenericContainer<?> S3 = new GenericContainer<>("motoserver/moto:5.0.28").withExposedPorts(5000);
    private static final Platform PLATFORM = new Platform();
    private static final String BUCKET = "organizations";
    private static final String HEADER = "type,species,sex,size,ageRange,colors,description\n";

    static {
        Startables.deepStart(POSTGRES, RABBIT, S3).join();
        // Test values for the default credentials of the SDK. Moto accepts any.
        System.setProperty("aws.accessKeyId", "test");
        System.setProperty("aws.secretAccessKey", "test");
        s3().createBucket(request -> request.bucket(BUCKET));
    }

    @Autowired
    private TestRestTemplate http;
    @Autowired
    private JdbcTemplate jdbc;
    @Autowired
    private RabbitTemplate rabbit;
    @Autowired
    private RabbitListenerEndpointRegistry listeners;
    @Autowired
    private BatchService batches;
    @Autowired
    private WorkScheduler scheduler;
    private final UUID admin = UUID.randomUUID();
    private final UUID owner = UUID.randomUUID();
    private UUID organization;

    @DynamicPropertySource
    static void infrastructure(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", POSTGRES::getJdbcUrl);
        registry.add("spring.datasource.username", POSTGRES::getUsername);
        registry.add("spring.datasource.password", POSTGRES::getPassword);
        registry.add("spring.rabbitmq.addresses", RABBIT::getAmqpUrl);
        registry.add("huellamap.organizations.storage.bucket", () -> BUCKET);
        registry.add("huellamap.organizations.storage.endpoint", OrganizationServiceIT::s3Url);
        registry.add("huellamap.organizations.reports.url", () -> PLATFORM.url);
        registry.add("huellamap.organizations.reports.token-url", () -> PLATFORM.url + "/token");
        registry.add("huellamap.organizations.reports.client-id", () -> "test");
        registry.add("huellamap.organizations.reports.client-secret", () -> "test");
        registry.add("huellamap.organizations.search-url", () -> PLATFORM.url);
        registry.add("huellamap.organizations.security.issuer", () -> PLATFORM.url);
        registry.add("huellamap.organizations.security.jwks-uri", () -> PLATFORM.url + "/jwks");
        byte[] masterKey = new byte[32];
        new SecureRandom().nextBytes(masterKey);
        registry.add("huellamap.organizations.webhooks.master-key", () -> Base64.getEncoder().encodeToString(masterKey));
        // The queues belong to HM-53, so the service does not declare them.
        var connection = new org.springframework.amqp.rabbit.connection.CachingConnectionFactory(URI.create(RABBIT.getAmqpUrl()));
        RabbitAdmin broker = new RabbitAdmin(connection);
        var work = QueueBuilder.durable("test.organization.work").quorum().deadLetterExchange("test.dead")
                .deadLetterRoutingKey("organization").build();
        var dead = QueueBuilder.durable("test.organization.dlq").quorum().build();
        var workExchange = new org.springframework.amqp.core.DirectExchange("test.work");
        var deadExchange = new org.springframework.amqp.core.DirectExchange("test.dead");
        broker.declareExchange(workExchange);
        broker.declareExchange(deadExchange);
        broker.declareQueue(work);
        broker.declareQueue(dead);
        broker.declareBinding(org.springframework.amqp.core.BindingBuilder.bind(work).to(workExchange).with("organization.batch.requested"));
        broker.declareBinding(org.springframework.amqp.core.BindingBuilder.bind(dead).to(deadExchange).with("organization"));
        connection.destroy();
    }

    private static String s3Url() {
        return "http://" + S3.getHost() + ":" + S3.getMappedPort(5000);
    }

    private static S3Client s3() {
        return S3Client.builder().endpointOverride(URI.create(s3Url())).forcePathStyle(true).region(Region.US_EAST_1)
                .credentialsProvider(StaticCredentialsProvider.create(AwsBasicCredentials.create("test", "test"))).build();
    }

    @BeforeEach
    void approvedOrganization() {
        // The default client waits for Retry-After and sends a 429 again by itself.
        http.getRestTemplate().setRequestFactory(new org.springframework.http.client.JdkClientHttpRequestFactory());
        jdbc.execute("TRUNCATE organization CASCADE");
        PLATFORM.reports.clear();
        PLATFORM.webhooks.clear();
        PLATFORM.searches.clear();
        PLATFORM.lostAnswers = 0;
        PLATFORM.webhookFailures = 0;
        PLATFORM.reportsDown = false;
        PLATFORM.beforeEachReport = () -> { };
        organization = apply(owner, "Refugio de prueba");
        decide(organization, "APPROVED", 200);
    }

    // ---- Requests ----------------------------------------------------------------------------

    private ResponseEntity<JsonNode> call(HttpMethod method, String path, String token, Object body) {
        HttpHeaders headers = new HttpHeaders();
        if (token != null) {
            headers.setBearerAuth(token);
        }
        return http.exchange("/api/organizations" + path, method, new HttpEntity<>(body, headers), JsonNode.class);
    }

    private JsonNode ok(HttpMethod method, String path, String token, Object body) {
        ResponseEntity<JsonNode> response = call(method, path, token, body);
        assertThat(response.getStatusCode().is2xxSuccessful()).as(path + " " + response).isTrue();
        return response.getBody();
    }

    private void refused(int status, String code, ResponseEntity<JsonNode> response) {
        assertThat(response.getStatusCode().value()).as(String.valueOf(response.getBody())).isEqualTo(status);
        assertThat(response.getBody().path("code").asText()).isEqualTo(code);
    }

    private static Map<String, Object> profile(String name) {
        return Map.of("name", name, "kind", "SHELTER", "locality", "Quito");
    }

    private UUID apply(UUID account, String name) {
        JsonNode created = ok(HttpMethod.POST, "", PLATFORM.token(account, "USER"), profile(name));
        assertThat(created.get("status").asText()).isEqualTo("PENDING");
        return UUID.fromString(created.get("id").asText());
    }

    private void decide(UUID id, String status, int expected) {
        assertThat(call(HttpMethod.PUT, "/admin/" + id + "/status", PLATFORM.token(admin, "ADMIN"),
                Map.of("status", status, "reason", "Prueba")).getStatusCode().value()).isEqualTo(expected);
    }

    private static String operator(UUID account) {
        return PLATFORM.token(account, "USER", "ORGANIZATION");
    }

    private UUID join(UUID account) {
        String code = ok(HttpMethod.POST, "/" + organization + "/invitations", operator(owner), null).get("code").asText();
        ok(HttpMethod.POST, "/invitations/accept", PLATFORM.token(account, "USER"), Map.of("code", code));
        return account;
    }

    private ResponseEntity<JsonNode> upload(UUID id, UUID batch, String csv, String token) {
        var form = new LinkedMultiValueMap<String, Object>();
        form.add("file", new ByteArrayResource(csv.getBytes(StandardCharsets.UTF_8)) {
            @Override
            public String getFilename() {
                return "reportes.csv";
            }
        });
        HttpHeaders headers = new HttpHeaders();
        headers.setBearerAuth(token);
        headers.setContentType(MediaType.MULTIPART_FORM_DATA);
        return http.exchange("/api/organizations/" + id + "/batches/" + batch, HttpMethod.PUT, new HttpEntity<>(form, headers), JsonNode.class);
    }

    private static String rows(int count) {
        StringBuilder text = new StringBuilder(HEADER);
        IntStream.range(0, count).forEach(i -> text.append("LOST,DOG,MALE,Mediano,Adulto,café,Reporte ").append(i).append('\n'));
        return text.toString();
    }

    private JsonNode finished(UUID batch, String status) {
        String path = "/" + organization + "/batches/" + batch;
        await().atMost(Duration.ofSeconds(40)).pollInterval(Duration.ofMillis(100)).untilAsserted(() ->
                assertThat(ok(HttpMethod.GET, path, operator(owner), null).get("status").asText()).isEqualTo(status));
        return ok(HttpMethod.GET, path, operator(owner), null);
    }

    // ---- Access ------------------------------------------------------------------------------

    private int actuator(String path, String token) {
        HttpHeaders headers = new HttpHeaders();
        if (token != null) {
            headers.setBearerAuth(token);
        }
        return http.exchange(path, HttpMethod.GET, new HttpEntity<>(headers), String.class).getStatusCode().value();
    }

    @Test
    void theAccountOfPrometheusReadsTheMetricsAndNeverActsAsAPerson() {
        // Keycloak gives USER to every account.
        String metrics = PLATFORM.token(UUID.randomUUID(), "USER", "METRICS_READER");
        assertThat(actuator("/actuator/prometheus", null)).isEqualTo(401);
        assertThat(actuator("/actuator/prometheus", PLATFORM.token(UUID.randomUUID(), "ADMIN"))).isEqualTo(403);
        assertThat(actuator("/actuator/prometheus", metrics)).isEqualTo(200);
        assertThat(actuator("/actuator/metrics", metrics)).isEqualTo(403);
        assertThat(actuator("/api/organizations/mine", metrics)).isEqualTo(403);
    }

    @Test
    void everyOperationNeedsRoleMembershipAndApproval() {
        UUID other = UUID.randomUUID();
        UUID foreign = apply(other, "Otra organización");
        decide(foreign, "APPROVED", 200);
        List<Map.Entry<HttpMethod, String>> operations = List.of(Map.entry(HttpMethod.GET, "/batches"),
                Map.entry(HttpMethod.GET, "/batches/" + UUID.randomUUID()), Map.entry(HttpMethod.GET, "/exports"),
                Map.entry(HttpMethod.POST, "/exports"), Map.entry(HttpMethod.GET, "/exports/" + UUID.randomUUID() + "/items"),
                Map.entry(HttpMethod.GET, "/quota"), Map.entry(HttpMethod.PUT, "/webhook"), Map.entry(HttpMethod.POST, "/invitations"));
        for (var operation : operations) {
            String path = "/" + organization + operation.getValue();
            Object body = operation.getValue().equals("/webhook") ? Map.of("url", PLATFORM.url + "/hook")
                    : operation.getKey() == HttpMethod.GET ? null : Map.of();
            assertThat(call(operation.getKey(), path, null, body).getStatusCode().value()).as(path).isEqualTo(401);
            // A member without the role, someone with the role of another organization, and an administrator.
            refused(403, "ROLE_REQUIRED", call(operation.getKey(), path, PLATFORM.token(owner, "USER"), body));
            refused(403, "NOT_A_MEMBER", call(operation.getKey(), path, operator(other), body));
            refused(403, "ROLE_REQUIRED", call(operation.getKey(), path, PLATFORM.token(admin, "ADMIN"), body));
            refused(403, "NOT_A_MEMBER", call(operation.getKey(), path, PLATFORM.token(admin, "ADMIN", "ORGANIZATION"), body));
        }
        refused(403, "NOT_A_MEMBER", upload(organization, UUID.randomUUID(), rows(1), operator(other)));
        refused(403, "ROLE_REQUIRED", upload(organization, UUID.randomUUID(), rows(1), PLATFORM.token(owner, "USER")));
        // One that does not exist looks the same as one of others.
        refused(403, "NOT_A_MEMBER", call(HttpMethod.GET, "/" + UUID.randomUUID() + "/quota", operator(other), null));

        ok(HttpMethod.GET, "/" + organization + "/quota", operator(owner), null);
        decide(organization, "SUSPENDED", 200);
        refused(403, "ORGANIZATION_NOT_APPROVED", call(HttpMethod.GET, "/" + organization + "/quota", operator(owner), null));
        refused(403, "ORGANIZATION_NOT_APPROVED", upload(organization, UUID.randomUUID(), rows(1), operator(owner)));
        assertThat(PLATFORM.reports).isEmpty();
    }

    @Test
    void refusesTokensThatAreNotForThisService() {
        String path = "/" + organization + "/quota";
        for (String token : List.of(PLATFORM.token(owner, "reports-service", Instant.now().plusSeconds(300), "ORGANIZATION"),
                PLATFORM.token(owner, "organization-service", Instant.now().minusSeconds(300), "ORGANIZATION"),
                new Platform().token(owner, "ORGANIZATION"))) {
            assertThat(call(HttpMethod.GET, path, token, null).getStatusCode().value()).isEqualTo(401);
        }
        assertThat(call(HttpMethod.GET, "/admin", operator(owner), null).getStatusCode().value()).isEqualTo(403);
        assertThat(call(HttpMethod.PUT, "/admin/" + organization + "/status", operator(owner), Map.of("status", "SUSPENDED"))
                .getStatusCode().value()).isEqualTo(403);
    }

    @Test
    void approvalFollowsItsStatesAndKeepsWhoDecided() {
        UUID applicant = UUID.randomUUID();
        UUID pending = apply(applicant, "Nueva");
        refused(409, "APPLICATION_PENDING", call(HttpMethod.POST, "", PLATFORM.token(applicant, "USER"), profile("Segunda")));
        refused(409, "NAME_TAKEN", call(HttpMethod.POST, "", PLATFORM.token(UUID.randomUUID(), "USER"), profile("NUEVA")));
        refused(403, "ORGANIZATION_NOT_APPROVED", call(HttpMethod.GET, "/" + pending + "/quota", operator(applicant), null));
        assertThat(ok(HttpMethod.GET, "/admin", PLATFORM.token(admin, "ADMIN"), null)).hasSize(1);
        decide(pending, "SUSPENDED", 409);
        decide(pending, "REJECTED", 200);
        decide(pending, "APPROVED", 409);
        apply(applicant, "Nueva");

        refused(409, "NAME_LOCKED", call(HttpMethod.PUT, "/" + organization, operator(owner), profile("Otro nombre")));
        assertThat(jdbc.queryForList("SELECT new_status FROM organization_decision WHERE actor_id = ? ORDER BY id",
                String.class, admin)).containsExactly("APPROVED", "REJECTED");
    }

    @Test
    void membersJoinWithACodeThatWorksOnceAndLoseAccessWhenRemoved() {
        UUID member = UUID.randomUUID();
        String code = ok(HttpMethod.POST, "/" + organization + "/invitations", operator(owner), null).get("code").asText();
        assertThat(jdbc.queryForObject("SELECT code_hash FROM invitation", String.class)).isNotEqualTo(code).hasSize(64);
        ok(HttpMethod.POST, "/invitations/accept", PLATFORM.token(member, "USER"), Map.of("code", code));
        refused(404, "INVITATION_INVALID", call(HttpMethod.POST, "/invitations/accept",
                PLATFORM.token(UUID.randomUUID(), "USER"), Map.of("code", code)));

        ok(HttpMethod.GET, "/" + organization + "/quota", operator(member), null);
        refused(403, "OWNER_REQUIRED", call(HttpMethod.POST, "/" + organization + "/invitations", operator(member), null));
        refused(403, "OWNER_REQUIRED", call(HttpMethod.DELETE, "/" + organization + "/members/" + owner, operator(member), null));
        refused(403, "OWNER_REQUIRED", call(HttpMethod.PUT, "/" + organization + "/members/" + member, operator(member), Map.of("role", "OWNER")));
        refused(409, "LAST_OWNER", call(HttpMethod.DELETE, "/" + organization + "/members/" + owner, operator(owner), null));

        ok(HttpMethod.DELETE, "/" + organization + "/members/" + member, operator(owner), null);
        refused(403, "NOT_A_MEMBER", call(HttpMethod.GET, "/" + organization + "/quota", operator(member), null));
    }

    // ---- Batches -----------------------------------------------------------------------------

    @Test
    void createsTwoHundredReportsOnceForTheMemberAndTheOrganization() {
        UUID member = join(UUID.randomUUID());
        UUID batch = UUID.randomUUID();
        // Some answers are lost after Reports saved the report: the retry must not repeat it.
        PLATFORM.lostAnswers = 2;
        assertThat(upload(organization, batch, rows(200), operator(member)).getStatusCode().value()).isEqualTo(202);

        JsonNode done = finished(batch, "COMPLETED");
        assertThat(done.get("created").asInt()).isEqualTo(200);
        assertThat(PLATFORM.reports).hasSize(200).allSatisfy((key, report) -> {
            assertThat(report.publisher()).isEqualTo(member.toString());
            assertThat(report.organization()).isEqualTo(organization.toString());
        });

        // The same request, the same message and the same rows again.
        assertThat(upload(organization, batch, rows(200), operator(member)).getBody().get("status").asText()).isEqualTo("COMPLETED");
        batches.process(organization, batch, 1);
        refused(409, "BATCH_CONFLICT", upload(organization, batch, rows(3), operator(member)));
        refused(409, "DUPLICATE_FILE", upload(organization, UUID.randomUUID(), rows(200), operator(owner)));
        assertThat(PLATFORM.reports).hasSize(200);
        assertThat(ok(HttpMethod.GET, "/" + organization + "/quota", operator(owner), null).at("/BATCH_ROWS/used").asInt()).isEqualTo(200);

        // 250 rows a day in this test: a refused batch leaves nothing behind.
        ResponseEntity<JsonNode> over = upload(organization, UUID.randomUUID(), rows(51), operator(owner));
        refused(429, "QUOTA_EXCEEDED", over);
        assertThat(over.getHeaders().getFirst(HttpHeaders.RETRY_AFTER)).matches("[1-9]\\d*");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM batch", Integer.class)).isEqualTo(1);
        assertThat(s3().listObjectsV2(request -> request.bucket(BUCKET).prefix("batches/" + organization)).contents()).hasSize(1);
    }

    @Test
    void reportsExactlyTheInvalidRowsAndProcessesTheRest() {
        StringBuilder csv = new StringBuilder(HEADER);
        List<Integer> wrong = new ArrayList<>();
        for (int row = 2; row <= 41; row++) {
            boolean invalid = row % 4 == 0;
            csv.append(invalid ? "LOST,DRAGON" : "LOST,DOG").append(",MALE,Mediano,Adulto,café,")
                    .append(row == 5 ? "RECHAZAR" : "Secreto").append(row).append('\n');
            if (invalid) {
                wrong.add(row);
            }
        }
        UUID batch = UUID.randomUUID();
        upload(organization, batch, csv.toString(), operator(owner));

        assertThat(finished(batch, "COMPLETED").get("created").asInt()).isEqualTo(29);
        JsonNode rejected = ok(HttpMethod.GET, "/" + organization + "/batches/" + batch + "/rows?status=REJECTED", operator(owner), null);
        Map<Integer, String> errors = new HashMap<>();
        rejected.forEach(row -> errors.put(row.get("row").asInt(), row.at("/errors/0/field").asText()));
        assertThat(wrong).hasSize(10);
        assertThat(errors).hasSize(11).containsEntry(5, "description").containsKeys(wrong.toArray(Integer[]::new));
        assertThat(rejected.toString()).doesNotContain("DRAGON", "Secreto");
    }

    @Test
    void aSuspensionStopsABatchThatAlreadyStarted() {
        PLATFORM.beforeEachReport = () -> {
            if (PLATFORM.reports.size() == 4) {
                jdbc.update("UPDATE organization SET status = 'SUSPENDED' WHERE id = ?", organization);
            }
        };
        UUID batch = UUID.randomUUID();
        upload(organization, batch, rows(50), operator(owner));

        await().atMost(Duration.ofSeconds(30)).until(() -> "CANCELLED".equals(
                jdbc.queryForObject("SELECT status FROM batch WHERE id = ?", String.class, batch)));
        assertThat(PLATFORM.reports).hasSize(5);
        decide(organization, "APPROVED", 200);
        PLATFORM.beforeEachReport = () -> { };
        upload(organization, batch, rows(50), operator(owner));
        assertThat(finished(batch, "COMPLETED").get("created").asInt()).isEqualTo(50);
        assertThat(PLATFORM.reports).hasSize(50);
    }

    @Test
    void aRemovedMemberCreatesNoMoreReports() {
        UUID member = join(UUID.randomUUID());
        listeners.getListenerContainer("batches").stop();
        UUID batch = UUID.randomUUID();
        try {
            upload(organization, batch, rows(3), operator(member));
            ok(HttpMethod.DELETE, "/" + organization + "/members/" + member, operator(owner), null);
        } finally {
            listeners.getListenerContainer("batches").start();
        }
        finished(batch, "CANCELLED");
        assertThat(PLATFORM.reports).isEmpty();
    }

    @Test
    void reportsUnavailableEndsAsFailedAndTheSameBatchContinuesLater() {
        PLATFORM.reportsDown = true;
        UUID batch = UUID.randomUUID();
        upload(organization, batch, rows(3), operator(owner));
        finished(batch, "FAILED");
        PLATFORM.reportsDown = false;
        upload(organization, batch, rows(3), operator(owner));
        assertThat(finished(batch, "COMPLETED").get("created").asInt()).isEqualTo(3);
    }

    @Test
    void theMessageFollowsItsContractAndAnInvalidOneIsSetAside() throws Exception {
        var container = listeners.getListenerContainer("batches");
        container.stop();
        String body;
        try {
            UUID batch = UUID.randomUUID();
            upload(organization, batch, rows(1), operator(owner));
            Message message = rabbit.receive("test.organization.work", 10_000);
            body = new String(message.getBody(), StandardCharsets.UTF_8);
            assertThat(message.getMessageProperties().getMessageId()).isEqualTo(Platform.JSON.readTree(body).get("eventId").asText());
        } finally {
            container.start();
        }
        var schema = JsonSchemaFactory.getInstance(SpecVersion.VersionFlag.V202012)
                .getSchema(getClass().getResourceAsStream("/contracts/organization/v1/schema.json"));
        assertThat(schema.validate(Platform.JSON.readTree(body))).isEmpty();
        assertThat(schema.validate(Platform.JSON.readTree(getClass().getResourceAsStream("/contracts/organization/v1/batch-requested.json")))).isEmpty();

        rabbit.send("test.work", "organization.batch.requested", new Message("{\"payload\":{}}".getBytes(), new MessageProperties()));
        assertThat(rabbit.receive("test.organization.dlq", 10_000)).isNotNull();
    }

    // ---- Exports and webhooks ----------------------------------------------------------------

    private static Map<String, Object> report(int number, String day) {
        Map<String, Object> report = new HashMap<>(Map.of("id", new UUID(71, number).toString(), "type", "LOST", "species", "DOG",
                "sex", "MALE", "size", "Mediano", "ageRange", "Adulto", "colors", List.of("café"), "createdAt", day + "T15:00:00Z",
                "description", "Llamar al 099 123 4567", "images", List.of(Map.of("id", "x"))));
        report.put("locality", number == 0 ? "=Quito 0991234567" : "=Quito");
        report.put("validUntil", "2027-02-01T00:00:00Z");
        report.put("latitude", -0.181);
        report.put("longitude", -78.485);
        return report;
    }

    private JsonNode export(Map<String, Object> filters) {
        JsonNode created = ok(HttpMethod.POST, "/" + organization + "/exports", operator(owner), filters);
        String path = "/" + organization + "/exports/" + created.get("id").asText();
        await().atMost(Duration.ofSeconds(20)).until(() ->
                "READY".equals(ok(HttpMethod.GET, path, operator(owner), null).get("status").asText()));
        return ok(HttpMethod.GET, path, operator(owner), null);
    }

    @Test
    void exportsOnlyApprovedFieldsOfTheChosenPeriodWithinTheQuota() {
        List<Map<String, Object>> published = new ArrayList<>();
        IntStream.range(0, 130).forEach(i -> published.add(report(i, i < 10 ? "2026-12-20" : i < 120 ? "2026-12-10" : "2026-11-30")));
        PLATFORM.published = published;

        JsonNode ready = export(Map.of("types", List.of("LOST"), "locality", "San José & Co",
                "publishedFrom", "2026-12-01", "publishedTo", "2026-12-15"));
        assertThat(ready.get("items").asInt()).isEqualTo(110);
        assertThat(PLATFORM.searches).allSatisfy(query -> assertThat(query).contains("type=LOST", "locality=San José & Co", "sort=NEWEST"));

        String path = "/" + organization + "/exports/" + ready.get("id").asText();
        JsonNode page = ok(HttpMethod.GET, path + "/items?page=1&size=100", operator(owner), null);
        assertThat(page.get("items")).hasSize(10);
        assertThat(page.at("/items/0").properties()).extracting(Map.Entry::getKey).containsExactlyInAnyOrder("id", "type", "species",
                "sex", "size", "ageRange", "breed", "colors", "locality", "latitude", "longitude", "publishedAt", "validUntil", "url");

        HttpHeaders headers = new HttpHeaders();
        headers.setBearerAuth(operator(owner));
        String csv = http.exchange("/api/organizations" + path + "/file", HttpMethod.GET, new HttpEntity<>(headers), String.class).getBody();
        assertThat(csv.lines()).hasSize(111);
        assertThat(csv).contains("'=Quito,").contains("https://web.example/reports/").doesNotContain("099", "Llamar", "images");

        String all = export(Map.of()).get("id").asText();
        assertThat(ok(HttpMethod.GET, "/" + organization + "/exports/" + all + "/items", operator(owner), null).toString())
                .doesNotContain("0991234567");
        refused(429, "QUOTA_EXCEEDED", call(HttpMethod.POST, "/" + organization + "/exports", operator(owner), Map.of()));
        refused(400, "DATE_ORDER", call(HttpMethod.POST, "/" + organization + "/exports", operator(owner),
                Map.of("publishedFrom", "2026-12-15", "publishedTo", "2026-12-01")));

        // An export of one organization cannot be read through another one.
        UUID other = UUID.randomUUID();
        UUID foreign = apply(other, "Otra");
        decide(foreign, "APPROVED", 200);
        refused(404, "NOT_FOUND", call(HttpMethod.GET, "/" + foreign + "/exports/" + all, operator(other), null));

        jdbc.update("UPDATE report_export SET finished_at = now() - interval '8 days'");
        scheduler.deleteOldFiles();
        refused(410, "EXPORT_EXPIRED", call(HttpMethod.GET, path + "/items", operator(owner), null));
        assertThat(s3().listObjectsV2(request -> request.bucket(BUCKET).prefix("exports/" + organization)).contents()).isEmpty();
    }

    @Test
    void aFinishedBatchSendsOneSignedMessageThatKeepsItsIdentifierOnRetries() throws Exception {
        String secret = ok(HttpMethod.PUT, "/" + organization + "/webhook", operator(owner), Map.of("url", PLATFORM.url + "/hook"))
                .get("secret").asText();
        PLATFORM.webhookFailures = 1;
        UUID batch = UUID.randomUUID();
        upload(organization, batch, rows(2), operator(owner));
        finished(batch, "COMPLETED");
        await().atMost(Duration.ofSeconds(20)).until(() ->
                "DELIVERED".equals(jdbc.queryForObject("SELECT status FROM webhook_delivery", String.class)));

        // The first attempt failed on purpose. The second has the same identifier, and there is no third.
        assertThat(PLATFORM.webhooks).hasSize(2).extracting(Platform.Webhook::id).containsOnly(PLATFORM.webhooks.get(0).id());
        Platform.Webhook received = PLATFORM.webhooks.get(1);
        assertThat(received.event()).isEqualTo("batch.finished");
        assertThat(Platform.JSON.readTree(received.body()).at("/data/created").asInt()).isEqualTo(2);
        assertThat(verifies(secret, received.signature(), received.body())).isTrue();
        assertThat(verifies(secret, received.signature(), received.body().replace("\"created\":2", "\"created\":3"))).isFalse();
        assertThat(verifies("whsec_other", received.signature(), received.body())).isFalse();
        assertThat(jdbc.queryForMap("SELECT * FROM organization").toString()).doesNotContain(secret);
    }

    /** What the documentation tells the receiver to do. */
    private static boolean verifies(String secret, String signature, String body) throws Exception {
        String[] parts = signature.split(",v1=");
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
        return HexFormat.of().formatHex(mac.doFinal((parts[0].substring(2) + "." + body).getBytes(StandardCharsets.UTF_8))).equals(parts[1]);
    }
}
