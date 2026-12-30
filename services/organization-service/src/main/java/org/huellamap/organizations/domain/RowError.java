package org.huellamap.organizations.domain;

/** Which field is wrong and why. It never repeats what was written in it. */
public record RowError(String field, String code) {
}
