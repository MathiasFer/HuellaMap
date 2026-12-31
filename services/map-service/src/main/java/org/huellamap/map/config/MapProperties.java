package org.huellamap.map.config;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

import java.time.Duration;
import java.time.ZoneId;
import java.util.List;

@ConfigurationProperties(prefix = "huellamap.map")
public record MapProperties(
        @DefaultValue Events events,
        @DefaultValue Consumer consumer,
        @DefaultValue Retry retry,
        @DefaultValue Cache cache,
        /* The day filters are calendar days of this zone. */
        @DefaultValue("America/Guayaquil") ZoneId timeZone,
        /* Reports per published geographic aggregate; values below 5 stop the service from starting. */
        @DefaultValue("5") int minimumAreaReports,
        /* Keep it off until report events carry a reliable provenance (docs/map-service.md). */
        @DefaultValue("false") boolean sourceFilterEnabled,
        @DefaultValue("90d") Duration quarantineRetention,
        @DefaultValue Security security) {

    public record Events(@DefaultValue("reports.events") String topic, @DefaultValue("map-service") String groupId) {
    }

    public record Consumer(@DefaultValue("false") boolean enabled, @DefaultValue("1") int concurrency,
                           /* Consecutive failures before the consumer health turns OUT_OF_SERVICE. */
                           @DefaultValue("5") int failureThreshold) {
    }

    public record Retry(@DefaultValue("1s") Duration initialInterval, @DefaultValue("2.0") double multiplier,
                        @DefaultValue("30s") Duration maxInterval, @DefaultValue("8") int maxRetries,
                        /* How long a partition stays paused before its record is retried again. */
                        @DefaultValue("2m") Duration recoveryPause) {
    }

    /** Items are groups, listed reports and heatmap cells: the memory bound of the cache. */
    public record Cache(@DefaultValue("10s") Duration lifetime, @DefaultValue("50000") long maximumItems) {
    }

    public record Security(@DefaultValue("http://localhost:8180/auth/realms/huellamap") String issuer, String jwksUri,
                           @DefaultValue({"map-service", "reports-service"}) List<String> audiences) {
    }
}
