package org.huellamap.analytics.support;

import org.apache.kafka.clients.admin.AdminClient;
import org.apache.kafka.clients.admin.AdminClientConfig;
import org.apache.kafka.clients.admin.NewTopic;
import org.apache.kafka.clients.consumer.OffsetAndMetadata;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.errors.TopicExistsException;
import org.apache.kafka.common.serialization.StringSerializer;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.kafka.KafkaContainer;
import org.testcontainers.lifecycle.Startables;
import org.testcontainers.utility.DockerImageName;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutionException;

/**
 * Real PostgreSQL and Kafka shared by the integration tests of the JVM. Each test class isolates
 * itself with its own topic, consumer group and database, because cached Spring contexts of other
 * classes keep their consumers running.
 */
public abstract class IntegrationTestSupport {
    protected static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>(DockerImageName.parse("postgres:16-alpine"))
            .withDatabaseName("analytics")
            .withUsername("analytics")
            .withPassword("integration-test-only");
    // Same broker version as compose and the QA data host. Kafka 3.9 validates the controller's
    // advertised listener, which Testcontainers derives from CONTROLLER://0.0.0.0; binding the
    // controller to localhost (single node, quorum voter 1@localhost:9094) fixes it (as in HM-39).
    protected static final KafkaContainer KAFKA = new KafkaContainer(DockerImageName.parse("apache/kafka:3.9.0"))
            .withEnv("KAFKA_LISTENERS", "PLAINTEXT://0.0.0.0:9092,BROKER://0.0.0.0:9093,CONTROLLER://localhost:9094");

    static {
        Startables.deepStart(POSTGRES, KAFKA).join();
    }

    /** Points the application at an empty database, an isolated topic and an exclusive group. */
    protected static void registerInfrastructure(DynamicPropertyRegistry registry, String isolation, int partitions) {
        registerInfrastructure(registry, isolation, partitions, partitions);
    }

    protected static void registerInfrastructure(DynamicPropertyRegistry registry, String isolation, int partitions,
                                                 int concurrency) {
        String database = createDatabase(isolation);
        registry.add("spring.datasource.url", () -> jdbcUrl(database));
        registry.add("spring.datasource.username", POSTGRES::getUsername);
        registry.add("spring.datasource.password", POSTGRES::getPassword);
        registry.add("spring.kafka.bootstrap-servers", KAFKA::getBootstrapServers);
        registry.add("huellamap.analytics.events.topic", () -> topic(isolation));
        registry.add("huellamap.analytics.events.group-id", () -> "analytics-service-" + isolation);
        registry.add("huellamap.analytics.consumer.concurrency", () -> Integer.toString(concurrency));
        registry.add("huellamap.analytics.retry.initial-interval", () -> "200ms");
        registry.add("huellamap.analytics.retry.max-interval", () -> "500ms");
        registry.add("huellamap.analytics.retry.max-retries", () -> "2");
        registry.add("huellamap.analytics.retry.recovery-pause", () -> "3s");
        registry.add("huellamap.analytics.security.issuer", () -> "http://localhost:9999/auth/realms/huellamap");
        createTopic(topic(isolation), partitions);
    }

    public static String jdbcUrl(String database) {
        return POSTGRES.getJdbcUrl().replace("/analytics?", "/" + database + "?");
    }

    /** Drops and creates a database named after the isolation key. */
    public static String createDatabase(String isolation) {
        String database = "analytics_" + isolation.replace('-', '_');
        try (Connection connection = DriverManager.getConnection(POSTGRES.getJdbcUrl(), POSTGRES.getUsername(),
                POSTGRES.getPassword()); Statement statement = connection.createStatement()) {
            statement.execute("DROP DATABASE IF EXISTS " + database + " WITH (FORCE)");
            statement.execute("CREATE DATABASE " + database);
        } catch (SQLException exception) {
            throw new IllegalStateException(exception);
        }
        return database;
    }

    public static String topic(String isolation) {
        return "reports.events." + isolation;
    }

    public static void createTopic(String topic, int partitions) {
        try (AdminClient admin = admin()) {
            admin.createTopics(List.of(new NewTopic(topic, partitions, (short) 1))).all().get();
        } catch (ExecutionException exception) {
            if (!(exception.getCause() instanceof TopicExistsException)) {
                throw new IllegalStateException(exception);
            }
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(exception);
        }
    }

    /** Publishes with the aggregateId as key, like Reports; returns the offset. */
    public static long publish(String topic, Integer partition, String key, String value) {
        try (KafkaProducer<String, String> producer = new KafkaProducer<>(Map.of(
                ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, KAFKA.getBootstrapServers(),
                ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, StringSerializer.class,
                ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, StringSerializer.class))) {
            return producer.send(new ProducerRecord<>(topic, partition, key, value)).get().offset();
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(exception);
        } catch (ExecutionException exception) {
            throw new IllegalStateException(exception);
        }
    }

    /** Publishes many records in order through one producer. */
    public static void publishAll(String topic, List<FixtureEvent> events) {
        try (KafkaProducer<String, String> producer = new KafkaProducer<>(Map.of(
                ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, KAFKA.getBootstrapServers(),
                ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, StringSerializer.class,
                ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, StringSerializer.class,
                ProducerConfig.MAX_IN_FLIGHT_REQUESTS_PER_CONNECTION, 1))) {
            for (FixtureEvent event : events) {
                producer.send(new ProducerRecord<>(topic, event.key(), event.json()));
            }
            producer.flush();
        }
    }

    public static long committedOffset(String groupId, String topic, int partition) {
        try (AdminClient admin = admin()) {
            Map<TopicPartition, OffsetAndMetadata> offsets =
                    admin.listConsumerGroupOffsets(groupId).partitionsToOffsetAndMetadata().get();
            OffsetAndMetadata offset = offsets.get(new TopicPartition(topic, partition));
            return offset == null ? 0 : offset.offset();
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(exception);
        } catch (ExecutionException exception) {
            throw new IllegalStateException(exception);
        }
    }

    /** Sum over partitions of the next offset to be written. */
    public static long endOffsetTotal(String topic, int partitions) {
        try (AdminClient admin = admin()) {
            Map<TopicPartition, org.apache.kafka.clients.admin.OffsetSpec> request = new java.util.HashMap<>();
            for (int p = 0; p < partitions; p++) {
                request.put(new TopicPartition(topic, p), org.apache.kafka.clients.admin.OffsetSpec.latest());
            }
            return admin.listOffsets(request).all().get().values().stream()
                    .mapToLong(org.apache.kafka.clients.admin.ListOffsetsResult.ListOffsetsResultInfo::offset).sum();
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(exception);
        } catch (ExecutionException exception) {
            throw new IllegalStateException(exception);
        }
    }

    /** True once the group committed every record of the topic (durably processed or quarantined). */
    public static boolean fullyConsumed(String groupId, String topic, int partitions) {
        long committed = 0;
        for (int p = 0; p < partitions; p++) {
            committed += committedOffset(groupId, topic, p);
        }
        return committed == endOffsetTotal(topic, partitions);
    }

    /** Moves a stopped group back to offset 0, as if every offset commit had been lost. */
    public static void rewindGroup(String groupId, String topic, int partitions) {
        try (AdminClient admin = admin()) {
            Map<TopicPartition, OffsetAndMetadata> offsets = new java.util.HashMap<>();
            for (int p = 0; p < partitions; p++) {
                offsets.put(new TopicPartition(topic, p), new OffsetAndMetadata(0));
            }
            admin.alterConsumerGroupOffsets(groupId, offsets).all().get();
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
