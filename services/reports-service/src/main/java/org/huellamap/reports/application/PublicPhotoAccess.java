package org.huellamap.reports.application;

import java.net.URI;
import java.time.Instant;

public record PublicPhotoAccess(URI url, Instant expiresAt) {}
