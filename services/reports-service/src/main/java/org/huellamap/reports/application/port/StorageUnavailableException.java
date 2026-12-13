package org.huellamap.reports.application.port;

/** The storage operation could not complete because its upstream is temporarily unavailable. */
public final class StorageUnavailableException extends RuntimeException {
    public StorageUnavailableException() {
        super("Report image storage is temporarily unavailable.");
    }
}
