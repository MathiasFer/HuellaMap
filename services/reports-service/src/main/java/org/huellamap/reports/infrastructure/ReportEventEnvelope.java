package org.huellamap.reports.infrastructure;

import com.fasterxml.jackson.databind.JsonNode;

import java.time.Instant;
import java.util.UUID;

public record ReportEventEnvelope(
        UUID eventId,
        UUID aggregateId,
        String eventType,
        @com.fasterxml.jackson.annotation.JsonFormat(shape = com.fasterxml.jackson.annotation.JsonFormat.Shape.STRING)
        Instant occurredAt,
        JsonNode payload) {
}
