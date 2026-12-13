package org.huellamap.search.domain;

/** A search request that violates a domain rule; maps to HTTP 400. */
public class InvalidSearchException extends IllegalArgumentException {
    public InvalidSearchException(String message) {
        super(message);
    }
}
