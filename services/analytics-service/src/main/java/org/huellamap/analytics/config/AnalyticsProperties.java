package org.huellamap.analytics.config;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

import java.time.Duration;
import java.time.ZoneId;
import java.util.List;

@ConfigurationProperties(prefix = "huellamap.analytics")
public record AnalyticsProperties(
        @DefaultValue Events events,
        @DefaultValue Consumer consumer,
        @DefaultValue Retry retry,
        @DefaultValue Indicators indicators,
        @DefaultValue Privacy privacy,
        @DefaultValue Retention retention,
        @DefaultValue Security security) {

    public record Events(
            @DefaultValue("reports.events") String topic,
            /* Exclusive group. A rebuild uses a new group against an empty database. */
            @DefaultValue("analytics-service") String groupId) {
    }

    public record Consumer(
            /* Off by default: the Reports outbox is paused until the contract is approved. */
            @DefaultValue("false") boolean enabled,
            @DefaultValue("1") int concurrency,
            /* Consecutive failures before the consumer health turns OUT_OF_SERVICE. */
            @DefaultValue("5") int failureThreshold) {
    }

    public record Retry(
            @DefaultValue("1s") Duration initialInterval,
            @DefaultValue("2.0") double multiplier,
            @DefaultValue("30s") Duration maxInterval,
            /* Retries per record before its partition is paused. */
            @DefaultValue("8") int maxRetries,
            /* How long a partition stays paused before the record is retried again. */
            @DefaultValue("2m") Duration recoveryPause) {
    }

    public record Indicators(
            @DefaultValue("America/Guayaquil") ZoneId timeZone,
            /* Median and p90 resolution times are withheld below this many resolutions (never below k). */
            @DefaultValue("5") int minimumResolutionSample) {
    }

    /**
     * Minimum group size k (see PrivacyPolicy): applied to every role. Lowering it below 5 needs a
     * documented privacy decision.
     */
    public record Privacy(@DefaultValue("5") int minimumGroupSize) {
    }

    public record Retention(
            @DefaultValue("30d") Duration inbox,
            @DefaultValue("30d") Duration resolvedQuarantine,
            @DefaultValue("90d") Duration openQuarantine) {
    }

    /**
     * Same Keycloak issuer and JWKS as Reports.
     *
     * <p>Temporary compatibility: Identity does not yet issue an {@code analytics-service} audience,
     * so tokens for the Reports audience are accepted by default. Remove it with
     * {@code OIDC_AUDIENCES=analytics-service} once Identity issues the new audience.
     */
    public record Security(
            @DefaultValue("http://localhost:8180/auth/realms/huellamap") String issuer,
            String jwksUri,
            @DefaultValue({"analytics-service", "reports-service"}) List<String> audiences) {
    }
}
