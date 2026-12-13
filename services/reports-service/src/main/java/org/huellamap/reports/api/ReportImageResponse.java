package org.huellamap.reports.api;

import java.time.Instant;
import java.util.UUID;

public record ReportImageResponse(UUID id, String contentType, long sizeBytes, Instant createdAt, boolean publicDisplay) {
}
