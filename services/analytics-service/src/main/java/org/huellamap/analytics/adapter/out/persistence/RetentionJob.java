package org.huellamap.analytics.adapter.out.persistence;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;

import java.time.Duration;

/**
 * Deletes bookkeeping that no longer serves a purpose:
 * <ul>
 *   <li>inbox rows after {@code inbox} (longer than Kafka retention, 7 days). Later redeliveries
 *       stay harmless: versions reject them, and schema 1 events only fill unknown facts;</li>
 *   <li>resolved quarantine entries after {@code resolvedQuarantine};</li>
 *   <li>open quarantine entries after {@code openQuarantine}, long after Kafka dropped the record
 *       and a retry became impossible.</li>
 * </ul>
 * The projection itself is kept: it is the analytics data.
 */
public class RetentionJob {
    private static final Logger LOGGER = LoggerFactory.getLogger(RetentionJob.class);

    private final JdbcTemplate jdbc;
    private final Duration inbox;
    private final Duration resolvedQuarantine;
    private final Duration openQuarantine;

    public RetentionJob(JdbcTemplate jdbc, Duration inbox, Duration resolvedQuarantine, Duration openQuarantine) {
        this.jdbc = jdbc;
        this.inbox = inbox;
        this.resolvedQuarantine = resolvedQuarantine;
        this.openQuarantine = openQuarantine;
    }

    @Scheduled(cron = "${huellamap.analytics.retention.cron:0 30 3 * * *}")
    public void purge() {
        int events = jdbc.update("DELETE FROM processed_event WHERE processed_at < now() - (? * interval '1 second')",
                inbox.toSeconds());
        int resolved = jdbc.update("""
                DELETE FROM quarantined_event
                 WHERE status <> 'OPEN' AND resolved_at < now() - (? * interval '1 second')
                """, resolvedQuarantine.toSeconds());
        int open = jdbc.update("""
                DELETE FROM quarantined_event
                 WHERE status = 'OPEN' AND first_seen_at < now() - (? * interval '1 second')
                """, openQuarantine.toSeconds());
        if (events + resolved + open > 0) {
            LOGGER.info("Retention removed {} inbox rows and {} quarantine entries.", events, resolved + open);
        }
    }
}
