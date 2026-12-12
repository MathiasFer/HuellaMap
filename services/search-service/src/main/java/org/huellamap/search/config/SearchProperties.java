package org.huellamap.search.config;

import org.huellamap.search.adapter.in.rebuild.IndexRebuildRunner;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

import java.time.Duration;
import java.util.List;
import java.util.UUID;

/** All Search settings, bound from {@code huellamap.search.*}. Defaults live here, not in YAML. */
@ConfigurationProperties("huellamap.search")
public record SearchProperties(
        @DefaultValue("live") Mode mode,
        @DefaultValue Events events,
        @DefaultValue Consumer consumer,
        @DefaultValue Retry retry,
        @DefaultValue Index index,
        @DefaultValue Retention retention,
        @DefaultValue Rebuild rebuild,
        @DefaultValue Security security) {

    public enum Mode {
        /** Serve the API and, when enabled, consume events into every generation being written. */
        LIVE,
        /** One-off job: rebuild, promote or abandon a generation, then exit. */
        REBUILD
    }

    public record Events(
            @DefaultValue("reports.events") String topic,
            @DefaultValue("search-service") String groupId) {
    }

    public record Consumer(
            @DefaultValue("false") boolean enabled,
            @DefaultValue("1") int concurrency,
            @DefaultValue("5") int failureThreshold) {
    }

    /**
     * Bounded retries for transient failures, then a recovery pause before the next cycle.
     * Defaults: 1s, 2s, 4s, ... capped at 30s, 8 retries (about 2.5 minutes), then 2 minutes paused.
     */
    public record Retry(
            @DefaultValue("1s") Duration initialInterval,
            @DefaultValue("2.0") double multiplier,
            @DefaultValue("30s") Duration maxInterval,
            @DefaultValue("8") int maxRetries,
            @DefaultValue("2m") Duration recoveryPause,
            @DefaultValue("30s") Duration synchronizerInterval) {
    }

    public record Index(
            @DefaultValue("huellamap-reports") String readAlias,
            @DefaultValue("huellamap-reports-v1") String initialIndex,
            @DefaultValue("true") boolean bootstrap,
            @DefaultValue("false") boolean refreshOnWrite) {
    }

    /** See {@code RetentionJob}. Inbox retention must exceed the Kafka topic retention (7 days in QA). */
    public record Retention(
            @DefaultValue("30d") Duration inbox,
            @DefaultValue("30d") Duration resolvedQuarantine,
            @DefaultValue("90d") Duration openQuarantine) {
    }

    public record Rebuild(
            String targetIndex,
            @DefaultValue("REBUILD") IndexRebuildRunner.Action action,
            @DefaultValue("false") boolean autoPromote,
            @DefaultValue("2h") Duration maxDuration, UUID reportId, Long version) {
    }

    /**
     * @param audiences accepted JWT audiences. {@code reports-service} is accepted temporarily so
     *                  that tokens issued for the existing Reports client keep working; remove it
     *                  (OIDC_AUDIENCES=search-service) once Identity issues a search-service audience.
     */
    public record Security(
            @DefaultValue("http://localhost:8180/auth/realms/huellamap") String issuer,
            String jwksUri,
            @DefaultValue({"search-service", "reports-service"}) List<String> audiences) {
    }
}
