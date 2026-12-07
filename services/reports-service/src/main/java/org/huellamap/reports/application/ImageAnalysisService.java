package org.huellamap.reports.application;

import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.micrometer.core.instrument.MeterRegistry;
import org.huellamap.reports.api.ImageAnalysisResponse;
import org.huellamap.reports.application.port.ImageAnalysisFailure;
import org.huellamap.reports.application.port.ImageAnalysisProvider;
import org.huellamap.reports.config.ImageAnalysisPolicy;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.time.Duration;
import java.util.Locale;
import java.util.function.Supplier;

import static org.huellamap.reports.application.port.ImageAnalysisFailure.Kind.*;
import static org.springframework.http.HttpStatus.SERVICE_UNAVAILABLE;

@Service
public class ImageAnalysisService {
    private static final String METRIC = "reports.image.analysis.";
    private final ImageAnalysisProvider provider;
    private final AnalysisImagePreparer preparer;
    private final ImageAnalysisPolicy policy;
    private final MeterRegistry metrics;
    private final CircuitBreaker breaker;
    private final Bulkhead bulkhead;

    ImageAnalysisService(ImageAnalysisProvider provider, AnalysisImagePreparer preparer,
                         ImageAnalysisPolicy policy, MeterRegistry metrics) {
        this.provider = provider;
        this.preparer = preparer;
        this.policy = policy;
        this.metrics = metrics;
        breaker = CircuitBreaker.of("imageAnalysis", CircuitBreakerConfig.custom()
                .slidingWindowSize(policy.windowSize()).minimumNumberOfCalls(policy.minimumCalls())
                .failureRateThreshold(policy.failureThreshold()).waitDurationInOpenState(policy.openDuration())
                .permittedNumberOfCallsInHalfOpenState(policy.halfOpenCalls())
                .ignoreException(error -> error instanceof ImageAnalysisFailure failure && failure.kind() == INTERRUPTED)
                .build());
        bulkhead = Bulkhead.of("imageAnalysis", BulkheadConfig.custom()
                .maxConcurrentCalls(policy.concurrency()).maxWaitDuration(Duration.ZERO).build());
        metrics.gauge(METRIC + "circuit.state", breaker, value -> value.getState().ordinal());
        breaker.getEventPublisher().onStateTransition(event ->
                metrics.counter(METRIC + "circuit.transitions", "transition",
                        event.getStateTransition().name()).increment());
    }

    public ImageAnalysisResponse analyze(Supplier<SanitizedImage> input) {
        long deadline = System.nanoTime() + policy.totalTimeout().toNanos();
        try {
            ImageAnalysisResponse result = bulkhead.executeSupplier(() -> {
                SanitizedImage image = input.get();
                if (!provider.available()) throw fallback("disabled");
                return execute(preparer.prepare(image), deadline);
            });
            metrics.counter(METRIC + "requests", "outcome", "success").increment();
            return result;
        } catch (BulkheadFullException ignored) {
            throw fallback("bulkhead");
        } catch (CallNotPermittedException ignored) {
            throw fallback("circuit_open");
        } catch (ImageAnalysisFailure failure) {
            throw fallback(failure.kind().name().toLowerCase(Locale.ROOT));
        }
    }

    private ImageAnalysisResponse execute(SanitizedImage image, long deadline) {
        for (int attempt = 1; ; attempt++) {
            Duration remaining = Duration.ofNanos(deadline - System.nanoTime());
            if (remaining.isNegative() || remaining.isZero()) {
                throw new ImageAnalysisFailure(TIMEOUT);
            }
            Duration timeout = remaining.compareTo(policy.attemptTimeout()) < 0 ? remaining : policy.attemptTimeout();
            try {
                return breaker.executeSupplier(() -> callProvider(image, timeout));
            } catch (ImageAnalysisFailure failure) {
                Duration delay = retryDelay(failure);
                if (attempt >= policy.maxAttempts() || delay == null || breaker.getState() != CircuitBreaker.State.CLOSED
                        || Duration.ofNanos(deadline - System.nanoTime()).compareTo(delay.plus(timeout)) < 0) {
                    throw failure;
                }
                try {
                    Thread.sleep(delay);
                } catch (InterruptedException exception) {
                    Thread.currentThread().interrupt();
                    throw new ImageAnalysisFailure(INTERRUPTED);
                }
                metrics.counter(METRIC + "retries").increment();
            }
        }
    }

    private Duration retryDelay(ImageAnalysisFailure failure) {
        if (failure.kind() == THROTTLED) return failure.retryAfter();
        if (failure.kind() != TRANSIENT && failure.kind() != TIMEOUT) return null;
        return failure.retryAfter() == null ? policy.retryDelay() : failure.retryAfter();
    }

    private ImageAnalysisResponse callProvider(SanitizedImage image, Duration timeout) {
        long start = System.nanoTime();
        String outcome = "success";
        try {
            return provider.analyze(image, timeout);
        } catch (ImageAnalysisFailure failure) {
            outcome = failure.kind().name().toLowerCase(Locale.ROOT);
            throw failure;
        } finally {
            metrics.timer(METRIC + "provider.latency", "outcome", outcome)
                    .record(Duration.ofNanos(System.nanoTime() - start));
        }
    }

    private ResponseStatusException fallback(String cause) {
        metrics.counter(METRIC + "requests", "outcome", "failure").increment();
        metrics.counter(METRIC + "fallback", "cause", cause).increment();
        return new ResponseStatusException(SERVICE_UNAVAILABLE,
                cause.equals("disabled") ? "Image analysis is not configured." : "Image analysis is temporarily unavailable.");
    }
}
