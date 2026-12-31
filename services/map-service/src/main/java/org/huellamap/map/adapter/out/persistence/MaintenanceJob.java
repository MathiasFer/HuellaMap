package org.huellamap.map.adapter.out.persistence;

import org.huellamap.map.application.QuarantineStore;
import org.huellamap.map.application.ReportProjectionService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;

import java.time.Duration;

/**
 * Erases the location and attributes of expired reports. Queries already exclude them from the
 * moment they expire; this only decides how long the data stays in the database.
 */
public class MaintenanceJob {
    private static final Logger LOGGER = LoggerFactory.getLogger(MaintenanceJob.class);
    private final ReportProjectionService projection;
    private final QuarantineStore quarantine;
    private final Duration quarantineRetention;

    public MaintenanceJob(ReportProjectionService projection, QuarantineStore quarantine, Duration quarantineRetention) {
        this.projection = projection;
        this.quarantine = quarantine;
        this.quarantineRetention = quarantineRetention;
    }

    @Scheduled(fixedDelayString = "${huellamap.map.expiry-interval:PT1M}", initialDelayString = "PT1M")
    public void removeExpiredReports() {
        int removed = projection.removeExpired();
        if (removed > 0) {
            LOGGER.info("{} expired reports were erased from the map.", removed);
        }
    }

    @Scheduled(cron = "${huellamap.map.retention-cron:0 40 3 * * *}")
    public void removeOldQuarantine() {
        quarantine.removeOlderThan(quarantineRetention);
    }
}
