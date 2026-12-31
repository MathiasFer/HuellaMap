package org.huellamap.reports.application;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class OutboxMonitoring {
    private static final Logger LOGGER = LoggerFactory.getLogger(OutboxMonitoring.class);
    private final JdbcTemplate jdbc;
    private final long maximumAgeSeconds;
    private volatile Backlog backlog = new Backlog(0, 0, 0);
    private boolean alertActive;

    public OutboxMonitoring(JdbcTemplate jdbc, MeterRegistry registry,
                            @Value("${huellamap.events.outbox-alert-age-seconds:120}") long maximumAgeSeconds) {
        if (maximumAgeSeconds < 1) {
            throw new IllegalArgumentException("Outbox alert age must be positive.");
        }
        this.jdbc = jdbc;
        this.maximumAgeSeconds = maximumAgeSeconds;
        Gauge.builder("reports.outbox.pending", this, monitoring -> monitoring.backlog.pending()).register(registry);
        Gauge.builder("reports.outbox.parked", this, monitoring -> monitoring.backlog.parked()).register(registry);
        Gauge.builder("reports.outbox.oldest.age.seconds", this, monitoring -> monitoring.backlog.oldestAgeSeconds())
                .register(registry);
    }

    @Scheduled(fixedDelayString = "${huellamap.events.outbox-metrics-delay-ms:30000}")
    public void sample() {
        backlog = jdbc.queryForObject("""
                SELECT count(*) FILTER (WHERE parked_at IS NULL) AS pending,
                       count(*) FILTER (WHERE parked_at IS NOT NULL) AS parked,
                       COALESCE(GREATEST(EXTRACT(EPOCH FROM now() -
                           min(created_at) FILTER (WHERE parked_at IS NULL)), 0), 0) AS oldest_seconds
                FROM outbox_event WHERE published_at IS NULL
                """, (rs, row) -> new Backlog(rs.getLong("pending"), rs.getLong("parked"),
                rs.getDouble("oldest_seconds")));
        boolean active = backlog.parked() > 0 || backlog.oldestAgeSeconds() >= maximumAgeSeconds;
        if (active && !alertActive) {
            LOGGER.warn("REPORTS_OUTBOX_BACKLOG_ALERT pending={} parked={} oldestSeconds={}",
                    backlog.pending(), backlog.parked(), backlog.oldestAgeSeconds());
        } else if (!active && alertActive) {
            LOGGER.info("REPORTS_OUTBOX_BACKLOG_RECOVERED");
        }
        alertActive = active;
    }

    private record Backlog(long pending, long parked, double oldestAgeSeconds) {}
}
