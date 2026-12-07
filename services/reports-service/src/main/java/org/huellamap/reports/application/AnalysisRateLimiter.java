package org.huellamap.reports.application;

import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

import java.util.UUID;

import static org.springframework.http.HttpStatus.TOO_MANY_REQUESTS;

@Component
public class AnalysisRateLimiter {
    private final JdbcTemplate jdbc;
    private final int limit;
    private final MeterRegistry metrics;

    public AnalysisRateLimiter(
            JdbcTemplate jdbc, MeterRegistry metrics,
            @Value("${huellamap.ai.groq.max-requests-per-hour:10}") int limit) {
        if (limit < 1) {
            throw new IllegalArgumentException("The image-analysis hourly request limit must be positive.");
        }
        this.jdbc = jdbc;
        this.metrics = metrics;
        this.limit = limit;
    }

    public void check(UUID subject) {
        Integer requestCount = jdbc.queryForObject("""
                INSERT INTO ai_analysis_rate_limit (subject_id, window_started_at, request_count)
                VALUES (?, now(), 1)
                ON CONFLICT (subject_id) DO UPDATE
                   SET request_count = CASE
                           WHEN ai_analysis_rate_limit.window_started_at < now() - interval '1 hour' THEN 1
                           ELSE least(ai_analysis_rate_limit.request_count + 1, ? + 1)
                       END,
                       window_started_at = CASE
                           WHEN ai_analysis_rate_limit.window_started_at < now() - interval '1 hour' THEN now()
                           ELSE ai_analysis_rate_limit.window_started_at
                       END
                RETURNING request_count
                """, Integer.class, subject, limit);
        if (requestCount == null || requestCount > limit) {
            metrics.counter("reports.image.analysis.rate.rejected").increment();
            throw new ResponseStatusException(TOO_MANY_REQUESTS, "Image analysis rate limit exceeded.");
        }
    }
}
