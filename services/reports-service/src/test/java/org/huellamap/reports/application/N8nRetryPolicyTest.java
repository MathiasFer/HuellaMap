package org.huellamap.reports.application;

import org.huellamap.reports.infrastructure.N8nDeliveryException;
import org.huellamap.reports.infrastructure.N8nDeliveryException.Kind;
import org.huellamap.reports.infrastructure.ReportRepository.FailureKind;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class N8nRetryPolicyTest {
    private static final Instant NOW = Instant.parse("2026-12-12T10:00:00Z");
    private final N8nRetryPolicy policy = new N8nRetryPolicy(5, 60_000, 900_000, Clock.fixed(NOW, ZoneOffset.UTC));

    @Test
    void fiveTransientFailuresUseIncreasingDelaysAndThenDeadLetter() {
        List<Long> delays = new ArrayList<>();
        N8nRetryPolicy.Decision decision = null;
        int attempts = 0;
        for (int failure = 1; failure <= 5; failure++) {
            decision = policy.afterFailure(new N8nDeliveryException(Kind.TRANSIENT, 503, "HTTP 503"), attempts, 0);
            attempts = decision.attempts();
            if (!decision.deadLettered()) delays.add(decision.nextAttemptAt().toEpochMilli() - NOW.toEpochMilli());
        }

        assertEquals(List.of(60_000L, 120_000L, 240_000L, 480_000L), delays);
        assertTrue(decision.deadLettered());
        assertEquals(5, decision.attempts());
    }

    @Test
    void outagesNeverDeadLetterAndBackOffToTheCap() {
        N8nRetryPolicy.Decision decision =
                policy.afterFailure(new N8nDeliveryException(Kind.UNAVAILABLE, null, "down"), 4, 50);

        assertEquals(FailureKind.UNAVAILABLE, decision.kind());
        assertEquals(4, decision.attempts());
        assertEquals(51, decision.unavailableRetries());
        assertEquals(NOW.plusMillis(900_000), decision.nextAttemptAt());
    }

    @Test
    void permanentFailuresAndUnknownErrorsAreClassified() {
        assertNull(policy.afterFailure(new N8nDeliveryException(Kind.PERMANENT, 422, "HTTP 422"), 0, 0)
                .nextAttemptAt());
        assertEquals(FailureKind.TRANSIENT,
                policy.afterFailure(new IllegalStateException("unexpected"), 0, 0).kind());
    }
}
