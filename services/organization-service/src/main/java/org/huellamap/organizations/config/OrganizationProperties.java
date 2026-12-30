package org.huellamap.organizations.config;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

import java.time.Duration;
import java.time.ZoneId;
import java.util.List;

@ConfigurationProperties(prefix = "huellamap.organizations")
public record OrganizationProperties(
        @DefaultValue Batches batches,
        @DefaultValue Quotas quotas,
        Storage storage,
        @DefaultValue Work work,
        @DefaultValue Reports reports,
        String searchUrl,
        String webUrl,
        @DefaultValue Webhooks webhooks,
        /* Days of the filters and of the quotas. */
        @DefaultValue("America/Guayaquil") ZoneId timeZone,
        /* Uploaded files and generated exports are deleted after this time. */
        @DefaultValue("7d") Duration fileRetention,
        Security security) {

    public record Batches(@DefaultValue("false") boolean enabled, String exchange, String routingKey, String queue) {
    }

    public record Quotas(@DefaultValue("20") int batchesPerDay, @DefaultValue("1000") int rowsPerDay,
                         @DefaultValue("20") int exportsPerDay) {
    }

    /** An empty endpoint means AWS S3. */
    public record Storage(String bucket, String endpoint, String region) {
    }

    /** The first wait doubles after every failure. An attempt that stops without saying so repeats after the lease. */
    public record Work(@DefaultValue("10m") Duration lease, @DefaultValue("15s") Duration firstRetry,
                       @DefaultValue("8") int maxFailures) {
    }

    public record Reports(String url, String tokenUrl, String clientId, String clientSecret) {
        @Override
        public String toString() {
            return "Reports[url=" + url + "]";
        }
    }

    /** Private targets and plain HTTP are only for the tests. */
    public record Webhooks(String masterKey, @DefaultValue("false") boolean allowPrivateTargets) {
        @Override
        public String toString() {
            return "Webhooks[]";
        }
    }

    public record Security(String issuer, String jwksUri, List<String> audiences) {
    }
}
