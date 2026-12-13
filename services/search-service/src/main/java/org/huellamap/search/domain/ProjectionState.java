package org.huellamap.search.domain;

import java.util.Objects;
import java.util.UUID;

/**
 * What the projection already knows about one report, stored outside Elasticsearch so that
 * ordering survives document deletion (Elasticsearch forgets deleted versions after
 * {@code index.gc_deletes}).
 *
 * @param lastVersion      highest aggregate version applied, or {@code null} if none was seen
 * @param removed          whether the report is currently out of the index
 * @param unorderedRemoval the last removal came from a legacy event without a version, so a
 *                         later versioned change cannot be proven newer than it
 * @param fingerprint      content of the last applied change at {@code lastVersion}
 */
public record ProjectionState(UUID reportId, Long lastVersion, boolean removed, boolean unorderedRemoval,
                              String fingerprint) {

    public ProjectionState {
        Objects.requireNonNull(reportId, "reportId");
    }

    public static ProjectionState unknown(UUID reportId) {
        return new ProjectionState(reportId, null, false, false, null);
    }
}
