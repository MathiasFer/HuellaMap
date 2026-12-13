package org.huellamap.reports.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

import java.time.Duration;

@ConfigurationProperties("huellamap.ai.groq.resilience")
public record ImageAnalysisPolicy(int windowSize, int minimumCalls, float failureThreshold,
                                  Duration openDuration, int halfOpenCalls, Duration attemptTimeout,
                                  Duration totalTimeout, int maxAttempts, Duration retryDelay, int concurrency) {
    public ImageAnalysisPolicy {
        if (windowSize < 1 || minimumCalls < 1 || minimumCalls > windowSize || halfOpenCalls < 1
                || failureThreshold <= 0 || failureThreshold > 100 || concurrency < 1
                || maxAttempts < 1 || maxAttempts > 2 || openDuration.isZero() || openDuration.isNegative()
                || attemptTimeout.isZero() || attemptTimeout.isNegative() || totalTimeout.compareTo(attemptTimeout) < 0
                || retryDelay.isNegative()) {
            throw new IllegalArgumentException("Invalid image analysis resilience settings.");
        }
    }
}
