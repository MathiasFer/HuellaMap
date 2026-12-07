package org.huellamap.reports.application.port;

import org.huellamap.reports.application.PublicPhotoAccess;

import java.time.Duration;

public interface ObjectStorage {
    String put(byte[] content, String contentType);

    byte[] get(String key);

    PublicPhotoAccess signGet(String key, Duration duration);
    void delete(String key);
}
