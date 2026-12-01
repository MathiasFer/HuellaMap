package org.huellamap.reports.infrastructure;

public interface ObjectStorage {
    String put(byte[] content, String contentType);

    byte[] get(String key);

    void delete(String key);
}
