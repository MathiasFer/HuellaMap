package org.huellamap.reports.application.port;

import java.time.Instant;
import java.util.Optional;
import java.util.UUID;

public interface ReportBackfill {
    record Scope(UUID reportId, Instant createdFrom, Instant createdBefore) {}

    record Progress(UUID id, Scope scope, Instant startedAt, UUID cursor, long nextBatch,
                    long enqueuedCount, boolean complete) {}

    Progress start(UUID id, Scope scope);

    Optional<Progress> get(UUID id);

    Optional<Progress> advance(UUID id, long batch, int limit);
}
