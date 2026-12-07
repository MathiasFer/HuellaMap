package org.huellamap.reports.infrastructure;

import java.util.UUID;

public record StoredImage(UUID id, String key, String contentType, long sizeBytes, boolean publicDisplay) {
}
