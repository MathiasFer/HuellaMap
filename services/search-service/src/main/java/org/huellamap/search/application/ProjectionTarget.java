package org.huellamap.search.application;

import java.util.Objects;
import java.util.regex.Pattern;

/**
 * The physical index generation a projector writes to. Deduplication and version state are
 * scoped to it, so a rebuild into a new generation replays every event from scratch.
 */
public record ProjectionTarget(String indexName) {
    private static final Pattern NAME = Pattern.compile("huellamap-reports-[a-z0-9][a-z0-9._-]{0,90}");

    public ProjectionTarget {
        Objects.requireNonNull(indexName, "indexName");
        if (!NAME.matcher(indexName).matches()) {
            throw new IllegalArgumentException("Index generations must match huellamap-reports-<suffix>.");
        }
    }
}
