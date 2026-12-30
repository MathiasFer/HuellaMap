package org.huellamap.reports.external;

import org.springframework.boot.context.properties.ConfigurationProperties;

import java.time.Duration;

@ConfigurationProperties("huellamap.external")
public record ExternalProperties(boolean enabled, String queue, Route retryRoute, Route deadLetterRoute,
                                 boolean autoPublishAllowed, double minimumConfidence, double minimumRelevance, Duration maximumAge) {
    public ExternalProperties {
        if (enabled && (queue == null || queue.isBlank() || retryRoute == null || deadLetterRoute == null)) {
            throw new IllegalArgumentException(
                    "External ingestion needs EXTERNAL_QUEUE, EXTERNAL_RETRY_ROUTE and EXTERNAL_DEAD_LETTER_ROUTE.");
        }
    }

    public record Route(String exchange, String key) {
        /** Spring converts the text of the configuration with this method. */
        public static Route valueOf(String text) {
            if (text.isBlank()) {
                return null;
            }
            String[] parts = text.split(":", 2);
            if (parts.length != 2 || parts[1].isBlank()) {
                throw new IllegalArgumentException("A route is exchange:key.");
            }
            return new Route(parts[0], parts[1]);
        }
    }
}
