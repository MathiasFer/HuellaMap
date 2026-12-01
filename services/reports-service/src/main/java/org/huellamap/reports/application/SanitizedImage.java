package org.huellamap.reports.application;

public record SanitizedImage(byte[] content, String contentType, int width, int height) {
}
