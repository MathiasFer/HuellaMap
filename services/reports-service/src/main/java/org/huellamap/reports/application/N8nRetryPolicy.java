package org.huellamap.reports.application;

import org.huellamap.reports.infrastructure.N8nDeliveryException;
import org.huellamap.reports.infrastructure.ReportRepository.FailureKind;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.time.Clock;
import java.time.Instant;

/**
 * Bounded retry policy for n8n deliveries.
 *
 * <ul>
 *   <li>TRANSIENT failures consume one of {@code maxAttempts} deliveries. Retries wait
 *       base, 2·base, 4·base ... capped at the maximum backoff. The last failure dead-letters.</li>
 *   <li>PERMANENT failures dead-letter immediately.</li>
 *   <li>UNAVAILABLE failures (n8n stopped, restarting or unreachable) never consume the budget,
 *       so an outage cannot lose or dead-letter an event. They back off with the same cap.</li>
 * </ul>
 */
@Component
public class N8nRetryPolicy {
    public record Decision(FailureKind kind, int attempts, int unavailableRetries, Instant nextAttemptAt) {
        public boolean deadLettered() {
            return nextAttemptAt == null;
        }
    }

    private final int maxAttempts;
    private final long baseBackoffMs;
    private final long maxBackoffMs;
    private final Clock clock;

    @Autowired
    public N8nRetryPolicy(
            @Value("${huellamap.events.max-attempts:5}") int maxAttempts,
            @Value("${huellamap.events.failed-event-retry-ms:60000}") long baseBackoffMs,
            @Value("${huellamap.events.failed-event-max-backoff-ms:900000}") long maxBackoffMs) {
        this(maxAttempts, baseBackoffMs, maxBackoffMs, Clock.systemUTC());
    }

    N8nRetryPolicy(int maxAttempts, long baseBackoffMs, long maxBackoffMs, Clock clock) {
        this.maxAttempts = Math.max(1, maxAttempts);
        this.baseBackoffMs = Math.max(1, baseBackoffMs);
        this.maxBackoffMs = Math.max(this.baseBackoffMs, maxBackoffMs);
        this.clock = clock;
    }

    public int maxAttempts() {
        return maxAttempts;
    }

    /**
     * @param attempts           failed deliveries already counted before this failure
     * @param unavailableRetries unreachable deliveries already counted before this failure
     */
    public Decision afterFailure(Throwable failure, int attempts, int unavailableRetries) {
        N8nDeliveryException.Kind kind = failure instanceof N8nDeliveryException delivery
                ? delivery.kind()
                : N8nDeliveryException.Kind.TRANSIENT;
        Instant now = clock.instant();
        return switch (kind) {
            case UNAVAILABLE -> new Decision(FailureKind.UNAVAILABLE, attempts, unavailableRetries + 1,
                    now.plusMillis(backoff(unavailableRetries + 1)));
            case PERMANENT -> new Decision(FailureKind.PERMANENT, attempts + 1, unavailableRetries, null);
            case TRANSIENT -> attempts + 1 >= maxAttempts
                    ? new Decision(FailureKind.TRANSIENT, attempts + 1, unavailableRetries, null)
                    : new Decision(FailureKind.TRANSIENT, attempts + 1, unavailableRetries,
                            now.plusMillis(backoff(attempts + 1)));
        };
    }

    /** Delay after the n-th counted failure: base · 2^(n-1), capped. */
    long backoff(int failures) {
        int exponent = Math.min(Math.max(failures - 1, 0), 30);
        long delay = baseBackoffMs << exponent;
        return delay <= 0 ? maxBackoffMs : Math.min(maxBackoffMs, delay);
    }
}
