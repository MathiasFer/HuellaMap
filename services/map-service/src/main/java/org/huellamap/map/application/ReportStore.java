package org.huellamap.map.application;

import org.huellamap.map.domain.MapReport;
import org.huellamap.map.domain.ProjectionState;

import java.time.Instant;
import java.util.UUID;

/** Output port: the projected reports. */
public interface ReportStore {
    /** The state of a report, locked until the current transaction ends. */
    ProjectionState lock(UUID reportId);

    /** @param report null to keep only a tombstone (id and version), without location or attributes */
    void save(UUID reportId, ProjectionState state, MapReport report);

    /** Reduces the reports whose validity ended to tombstones; returns how many. */
    int removeExpired(Instant now);
}
