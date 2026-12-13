package org.huellamap.search.application.port.out;

import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.domain.ProcessingOutcome;
import org.huellamap.search.domain.ProjectionState;
import org.huellamap.search.domain.ReportEvent;

import java.util.UUID;

/**
 * Persistent inbox (processed event ids) and per-report version state. Calls must run inside
 * {@link UnitOfWork} so that the inbox entry and the state change commit together.
 */
public interface ProjectionLedger {

    /** Returns the current state and holds a lock on it until the unit of work ends. */
    ProjectionState lock(ProjectionTarget target, UUID reportId);

    boolean isProcessed(ProjectionTarget target, UUID eventId);

    void record(ProjectionTarget target, ReportEvent event, ProjectionState state, ProcessingOutcome outcome);
}
