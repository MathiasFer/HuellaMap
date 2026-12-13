package org.huellamap.search.support;

import org.apache.kafka.clients.admin.AdminClient;
import org.apache.kafka.clients.admin.AdminClientConfig;
import org.apache.kafka.clients.admin.NewTopic;
import org.apache.kafka.clients.consumer.OffsetAndMetadata;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.errors.TopicExistsException;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.containers.wait.strategy.Wait;
import org.testcontainers.kafka.KafkaContainer;
import org.testcontainers.lifecycle.Startables;
import org.testcontainers.utility.DockerImageName;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.sql.Statement;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutionException;

/**
 * Real PostgreSQL, Kafka and Elasticsearch shared by all integration tests in the JVM. Each test
 * class isolates itself with its own topic, consumer group and index aliases, because cached
 * Spring contexts of other classes keep their consumers running.
 */
public abstract class IntegrationTestSupport {
    // Same images as the local stack and the QA data host.
    protected static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>(DockerImageName.parse("postgres:16-alpine"))
            .withDatabaseName("search")
            .withUsername("search")
            .withPassword("integration-test-only");
    // Same broker version as compose and the QA data host. Kafka 3.9 also validates the
    // controller's advertised listener, which Testcontainers derives from CONTROLLER://0.0.0.0;
    // binding the controller to localhost (single node, quorum voter 1@localhost:9094) fixes it.
    protected static final KafkaContainer KAFKA = new KafkaContainer(DockerImageName.parse("apache/kafka:3.9.0"))
            .withEnv("KAFKA_LISTENERS", "PLAINTEXT://0.0.0.0:9092,BROKER://0.0.0.0:9093,CONTROLLER://localhost:9094");
    protected static final GenericContainer<?> ELASTICSEARCH =
            new GenericContainer<>(DockerImageName.parse("docker.elastic.co/elasticsearch/elasticsearch:8.17.3"))
                    .withEnv("discovery.type", "single-node")
                    .withEnv("xpack.security.enabled", "false")
                    .withEnv("ES_JAVA_OPTS", "-Xms512m -Xmx512m")
                    .withExposedPorts(9200)
                    .waitingFor(Wait.forHttp("/_cluster/health?wait_for_status=yellow&timeout=60s")
                            .forPort(9200).withStartupTimeout(Duration.ofMinutes(3)));

    static {
        Startables.deepStart(POSTGRES, KAFKA, ELASTICSEARCH).join();
    }

    protected static void registerInfrastructure(DynamicPropertyRegistry registry, String isolation) {
        String database = createDatabase(isolation);
        registry.add("spring.datasource.url", () -> POSTGRES.getJdbcUrl().replace("/search?", "/" + database + "?"));
        registry.add("spring.datasource.username", POSTGRES::getUsername);
        registry.add("spring.datasource.password", POSTGRES::getPassword);
        registry.add("spring.kafka.bootstrap-servers", KAFKA::getBootstrapServers);
        registry.add("spring.elasticsearch.uris",
                () -> "http://" + ELASTICSEARCH.getHost() + ":" + ELASTICSEARCH.getMappedPort(9200));
        registry.add("spring.elasticsearch.socket-timeout", () -> "3s");
        registry.add("huellamap.search.events.topic", () -> topic(isolation));
        registry.add("huellamap.search.events.group-id", () -> "search-service-" + isolation);
        registry.add("huellamap.search.index.read-alias", () -> "huellamap-reports-" + isolation);
        registry.add("huellamap.search.index.initial-index", () -> "huellamap-reports-" + isolation + "-v1");
        registry.add("huellamap.search.index.refresh-on-write", () -> "true");
        registry.add("huellamap.search.retry.initial-interval", () -> "200ms");
        registry.add("huellamap.search.retry.max-interval", () -> "1s");
        registry.add("huellamap.search.retry.max-retries", () -> "3");
        registry.add("huellamap.search.retry.recovery-pause", () -> "3s");
        registry.add("huellamap.search.retry.synchronizer-interval", () -> "2s");
        registry.add("huellamap.search.security.issuer", () -> "http://localhost:9999/auth/realms/huellamap");
        createTopic(topic(isolation));
    }

    /** Each test class gets its own database: the generation registry is global per database. */
    private static String createDatabase(String isolation) {
        String database = "search_" + isolation.replace('-', '_');
        try (Connection connection = DriverManager.getConnection(POSTGRES.getJdbcUrl(), POSTGRES.getUsername(),
                POSTGRES.getPassword()); Statement statement = connection.createStatement()) {
            statement.execute("DROP DATABASE IF EXISTS " + database);
            statement.execute("CREATE DATABASE " + database);
        } catch (SQLException exception) {
            throw new IllegalStateException(exception);
        }
        return database;
    }

    public static String topic(String isolation) {
        return "reports.events." + isolation;
    }

    /** One partition, like the QA topic, so test events keep their relative order. */
    private static void createTopic(String topic) {
        try (AdminClient admin = admin()) {
            admin.createTopics(List.of(new NewTopic(topic, 1, (short) 1))).all().get();
        } catch (ExecutionException exception) {
            if (!(exception.getCause() instanceof TopicExistsException)) {
                throw new IllegalStateException(exception);
            }
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(exception);
        }
    }

    protected static long committedOffset(String groupId, String topic) {
        try (AdminClient admin = admin()) {
            Map<TopicPartition, OffsetAndMetadata> offsets =
                    admin.listConsumerGroupOffsets(groupId).partitionsToOffsetAndMetadata().get();
            OffsetAndMetadata offset = offsets.get(new TopicPartition(topic, 0));
            return offset == null ? 0 : offset.offset();
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(exception);
        } catch (ExecutionException exception) {
            throw new IllegalStateException(exception);
        }
    }

    private static AdminClient admin() {
        return AdminClient.create(Map.of(AdminClientConfig.BOOTSTRAP_SERVERS_CONFIG, KAFKA.getBootstrapServers()));
    }
}
