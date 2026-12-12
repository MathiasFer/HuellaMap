package org.huellamap.search.application;

/**
 * The index refused an operation for a reason no retry can fix (for example a mapping
 * rejection). Any other index failure is treated as transient.
 */
public class PermanentIndexingException extends RuntimeException {

    public PermanentIndexingException(String message, Throwable cause) {
        super(message, cause);
    }
}
