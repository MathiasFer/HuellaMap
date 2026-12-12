package org.huellamap.analytics;

import org.huellamap.analytics.adapter.in.kafka.ConsumerProgress;
import org.huellamap.analytics.support.Events;
import org.huellamap.analytics.support.IntegrationTestSupport;
import org.huellamap.analytics.support.ReportHistory;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

/**
 * A persistence failure is transient: the record is retried with backoff, then only its partition
 * is paused and its offset stays uncommitted, while the other partition keeps flowing through the
 * same consumer. Once the database accepts the write again the record is projected exactly once.
 */
@SpringBootTest(properties = "huellamap.analytics.consumer.enabled=true")
class ConsumerFailureIT extends IntegrationTestSupport {
    private static final String ISOLATION = "failure";
    private static final String TOPIC = topic(ISOLATION);
    private static final String GROUP = "analytics-service-" + ISOLATION;
    private static final UUID BLOCKED = UUID.randomUUID();

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        // Two partitions, one consumer thread: a stuck partition must not block the other one.
        registerInfrastructure(registry, ISOLATION, 2, 1);
    }

    @Autowired
    private JdbcTemplate jdbc;
    @Autowired
    private ConsumerProgress progress;

    private static String created(UUID report) {
        Instant at = Instant.parse("2026-11-20T12:00:00Z");
        return Events.v2Report(UUID.randomUUID(), "ReportCreated", report, 0,
                new Events.ReportState("LOST", "DOG", "MALE", "Mediano", "Adulto", "Conocoto", "PUBLISHED", at,
                        ReportHistory.FUTURE, at)).json();
    }

    private long facts(UUID report) {
        return jdbc.queryForObject("SELECT count(*) FROM report_fact WHERE report_id = ? AND species IS NOT NULL",
                Long.class, report);
    }

    @Test
    void aFailingWritePausesOnlyItsPartitionWithoutCommittingAndRecovers() {
        // The database rejects writes for one report, as an outage would for every write.
        jdbc.execute("""
                CREATE FUNCTION reject_blocked() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                  IF NEW.report_id = '%s' THEN RAISE EXCEPTION 'simulated database failure'; END IF;
                  RETURN NEW;
                END $$""".formatted(BLOCKED));
        jdbc.execute("CREATE TRIGGER reject_blocked BEFORE INSERT OR UPDATE ON report_fact"
                + " FOR EACH ROW EXECUTE FUNCTION reject_blocked()");

        long blockedOffset = publish(TOPIC, 0, BLOCKED.toString(), created(BLOCKED));
        UUID behind = UUID.randomUUID();
        publish(TOPIC, 0, behind.toString(), created(behind));
        await().atMost(Duration.ofSeconds(30)).until(() -> progress.pausedPartitions().containsKey(0));

        List<UUID> flowing = new ArrayList<>();
        for (int i = 0; i < 4; i++) {
            UUID report = UUID.randomUUID();
            flowing.add(report);
            publish(TOPIC, 1, report.toString(), created(report));
        }
        await().atMost(Duration.ofSeconds(20)).until(() -> flowing.stream().allMatch(r -> facts(r) == 1));
        await().atMost(Duration.ofSeconds(10)).until(() -> committedOffset(GROUP, TOPIC, 1) == 4);
        // Across several pause/retry cycles the blocked record and the one behind it stay uncommitted.
        await().during(Duration.ofSeconds(8)).atMost(Duration.ofSeconds(12)).pollInterval(Duration.ofMillis(500))
                .until(() -> committedOffset(GROUP, TOPIC, 0) == blockedOffset && facts(behind) == 0);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM quarantined_event", Long.class))
                .as("a transient failure is never quarantined").isZero();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM report_fact WHERE report_id = ?", Long.class, BLOCKED))
                .as("no placeholder row is left by the failed write").isZero();

        jdbc.execute("DROP TRIGGER reject_blocked ON report_fact");
        await().atMost(Duration.ofSeconds(30)).until(() -> facts(BLOCKED) == 1);
        await().atMost(Duration.ofSeconds(30)).until(() -> facts(behind) == 1);
        await().atMost(Duration.ofSeconds(10)).until(() -> committedOffset(GROUP, TOPIC, 0) == blockedOffset + 2);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM processed_event WHERE report_id = ?", Long.class, BLOCKED))
                .isEqualTo(1);
        await().atMost(Duration.ofSeconds(10)).until(() -> progress.pausedPartitions().isEmpty());
    }
}
