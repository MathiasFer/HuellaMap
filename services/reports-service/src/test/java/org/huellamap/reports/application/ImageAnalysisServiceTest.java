package org.huellamap.reports.application;

import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.huellamap.reports.api.ImageAnalysisResponse;
import org.huellamap.reports.application.port.ImageAnalysisFailure;
import org.huellamap.reports.application.port.ImageAnalysisProvider;
import org.huellamap.reports.config.ImageAnalysisPolicy;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

import javax.imageio.ImageIO;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.huellamap.reports.application.port.ImageAnalysisFailure.Kind.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

class ImageAnalysisServiceTest {
    private static final Duration OPEN_TIME = Duration.ofMillis(100);
    private static final SanitizedImage IMAGE = png(12, 12);
    private static final ImageAnalysisResponse SUGGESTION = new ImageAnalysisResponse(
            true, "DOG", null, null, null, "UNKNOWN", List.of("negro"), "Perro de pelaje corto.", 0.8, true);
    private final ImageAnalysisProvider provider = mock(ImageAnalysisProvider.class);
    private final SimpleMeterRegistry metrics = new SimpleMeterRegistry();

    @Test
    void circuitOpensRejectsCallsAndRecoversThroughHalfOpen() throws Exception {
        var service = service(1, Duration.ofSeconds(2));
        when(provider.analyze(any(), any())).thenThrow(new ImageAnalysisFailure(TRANSIENT));
        assertState(CircuitBreaker.State.CLOSED);
        for (int count = 0; count < 5; count++) {
            reject(service, IMAGE, 503);
        }
        assertState(CircuitBreaker.State.OPEN);
        reject(service, IMAGE, 503);
        verify(provider, times(5)).analyze(any(), any());

        doReturn(SUGGESTION).when(provider).analyze(any(), any());
        Thread.sleep(OPEN_TIME.plusMillis(50));
        assertEquals(SUGGESTION, service.analyze(() -> IMAGE));
        assertState(CircuitBreaker.State.HALF_OPEN);
        assertEquals(SUGGESTION, service.analyze(() -> IMAGE));
        assertState(CircuitBreaker.State.CLOSED);

        for (String transition : List.of("CLOSED_TO_OPEN", "OPEN_TO_HALF_OPEN", "HALF_OPEN_TO_CLOSED")) {
            assertEquals(1, metrics.get("reports.image.analysis.circuit.transitions")
                    .tag("transition", transition).counter().count());
        }
        assertEquals(1, metrics.get("reports.image.analysis.fallback").tag("cause", "circuit_open").counter().count());
    }

    @Test
    void retriesAtMostOnceAndDoesNotRetryInvalidCredentialsOrQuotaWithoutGuidance() {
        var service = service(2, Duration.ofSeconds(2));
        when(provider.analyze(any(), any())).thenThrow(new ImageAnalysisFailure(TRANSIENT)).thenReturn(SUGGESTION);
        assertEquals(SUGGESTION, service.analyze(() -> IMAGE));
        verify(provider, times(2)).analyze(any(), any());
        assertEquals(1, metrics.get("reports.image.analysis.retries").counter().count());

        clearInvocations(provider);
        doThrow(new ImageAnalysisFailure(REJECTED)).when(provider).analyze(any(), any());
        reject(service, IMAGE, 503);
        verify(provider, times(1)).analyze(any(), any());

        clearInvocations(provider);
        doThrow(new ImageAnalysisFailure(THROTTLED)).when(provider).analyze(any(), any());
        reject(service, IMAGE, 503);
        verify(provider, times(1)).analyze(any(), any());
    }

    @Test
    void respectsRetryAfterAndSkipsRetryWhenTheBudgetCannotFitIt() {
        var service = service(2, Duration.ofSeconds(2));
        when(provider.analyze(any(), any())).thenThrow(new ImageAnalysisFailure(THROTTLED, Duration.ofMillis(40)))
                .thenReturn(SUGGESTION);
        long start = System.nanoTime();
        assertEquals(SUGGESTION, service.analyze(() -> IMAGE));
        assertTrue(System.nanoTime() - start >= Duration.ofMillis(40).toNanos());

        clearInvocations(provider);
        doThrow(new ImageAnalysisFailure(THROTTLED, Duration.ofSeconds(5))).when(provider).analyze(any(), any());
        reject(service, IMAGE, 503);
        verify(provider).analyze(any(), any());
    }

    @Test
    void validatesDecodedDimensionsAndSkipsDisabledProvider() {
        var service = service(2, Duration.ofSeconds(2));
        reject(service, new SanitizedImage(IMAGE.content(), IMAGE.contentType(), 1, 1), 400);
        reject(service, new SanitizedImage(new byte[]{1, 2, 3}, "image/png", 12, 12), 400);
        assertState(CircuitBreaker.State.CLOSED);
        when(provider.available()).thenReturn(false);
        reject(service, IMAGE, 503);
        verify(provider, never()).analyze(any(), any());
    }

    @Test
    void resizesOnlyTheCopySentToTheProvider() {
        var service = service(1, Duration.ofSeconds(2));
        when(provider.analyze(any(), any())).thenAnswer(call -> {
            SanitizedImage image = call.getArgument(0);
            assertEquals(1024, image.width());
            assertEquals(512, image.height());
            assertEquals("image/jpeg", image.contentType());
            return SUGGESTION;
        });
        assertEquals(SUGGESTION, service.analyze(() -> png(1600, 800)));
    }

    @Test
    void burstOfOneHundredRequestsCannotExceedTwoActiveProviderCalls() throws Exception {
        var service = service(1, Duration.ofSeconds(8));
        var ready = new CountDownLatch(2);
        var release = new CountDownLatch(1);
        var calls = new AtomicInteger();
        when(provider.analyze(any(), any())).thenAnswer(call -> {
            calls.incrementAndGet();
            ready.countDown();
            assertTrue(release.await(5, TimeUnit.SECONDS));
            return SUGGESTION;
        });
        try (var executor = Executors.newVirtualThreadPerTaskExecutor()) {
            var first = executor.submit(() -> service.analyze(() -> IMAGE));
            var second = executor.submit(() -> service.analyze(() -> IMAGE));
            try {
                assertTrue(ready.await(3, TimeUnit.SECONDS));
                var rejected = java.util.stream.IntStream.range(0, 100).mapToObj(index ->
                        executor.submit(() -> reject(service, IMAGE, 503))).toList();
                for (var attempt : rejected) attempt.get(3, TimeUnit.SECONDS);
                assertEquals(2, calls.get());
                assertEquals(100, metrics.get("reports.image.analysis.fallback").tag("cause", "bulkhead").counter().count());
                assertState(CircuitBreaker.State.CLOSED);
            } finally {
                release.countDown();
            }
            assertEquals(SUGGESTION, first.get());
            assertEquals(SUGGESTION, second.get());
        }
    }

    private ImageAnalysisService service(int attempts, Duration total) {
        when(provider.available()).thenReturn(true);
        var policy = new ImageAnalysisPolicy(10, 5, 50, OPEN_TIME, 2,
                Duration.ofMillis(500), total, attempts, Duration.ofMillis(10), 2);
        return new ImageAnalysisService(provider, new AnalysisImagePreparer(), policy, metrics);
    }

    private void assertState(CircuitBreaker.State expected) {
        assertEquals(expected.ordinal(), metrics.get("reports.image.analysis.circuit.state").gauge().value());
    }

    private static void reject(ImageAnalysisService service, SanitizedImage image, int status) {
        assertEquals(status, assertThrows(ResponseStatusException.class, () -> service.analyze(() -> image))
                .getStatusCode().value());
    }

    private static SanitizedImage png(int width, int height) {
        try {
            var png = new ByteArrayOutputStream();
            ImageIO.write(new BufferedImage(width, height, BufferedImage.TYPE_INT_RGB), "png", png);
            return new SanitizedImage(png.toByteArray(), "image/png", width, height);
        } catch (IOException failure) {
            throw new AssertionError(failure);
        }
    }
}
