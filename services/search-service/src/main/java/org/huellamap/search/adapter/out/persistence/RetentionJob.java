package org.huellamap.search.adapter.out.persistence;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;

import java.time.Duration;

/**
 * Retention policy for Search's own tables:
 * <ul>
 *   <li>inbox rows ({@code processed_event}) after {@code inbox}: a redelivery older than that
 *       can only come from an explicit offset reset, and the per-report version state, which is
 *       never pruned, still rejects it as stale or unchanged. Keep it above the Kafka retention;</li>
 *   <li>resolved quarantine entries after {@code resolvedQuarantine};</li>
 *   <li>open quarantine entries after {@code openQuarantine}: by then the record has left the
 *       Kafka log and only a Reports republication can recover the report.</li>
 * </ul>
 * Quarantine holds no message bodies, so retention bounds volume, not exposure.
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

    @Scheduled(cron = "${huellamap.search.retention.cron:0 15 3 * * *}")
    public void prune() {
        int inboxRows = jdbc.update(
                "DELETE FROM processed_event WHERE processed_at < now() - (? * interval '1 second')",
                inbox.toSeconds());
        int resolved = jdbc.update("""
                DELETE FROM dead_letter_event
                 WHERE resolved_at IS NOT NULL AND resolved_at < now() - (? * interval '1 second')
                """, resolvedQuarantine.toSeconds());
        int open = jdbc.update("""
                DELETE FROM dead_letter_event
                 WHERE resolved_at IS NULL AND first_seen_at < now() - (? * interval '1 second')
                """, openQuarantine.toSeconds());
        if (inboxRows + resolved + open > 0) {
            LOGGER.info("Retention removed {} inbox rows, {} resolved and {} expired quarantine entries.",
                    inboxRows, resolved, open);
        }
    }
}
