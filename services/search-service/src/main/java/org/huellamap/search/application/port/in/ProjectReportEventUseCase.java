package org.huellamap.search.application.port.in;

import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.SourcePosition;
import org.huellamap.search.domain.ProcessingOutcome;
import org.huellamap.search.domain.ReportEvent;

/** Command side of Search: apply one Reports event, exactly once in effect. */
public interface ProjectReportEventUseCase {

    /**
     * Live consumption: applies the event to every generation being written (the active one
     * and, during a rebuild, the building one) and records the consumer position.
     *
     * @return the outcome for the active generation
     */
    ProcessingOutcome project(ReportEvent event, SourcePosition position);

    /** Rebuild replay into one generation. */
    ProcessingOutcome replay(ReportEvent event, ProjectionTarget target, SourcePosition position);

    /** Quarantines a message that could not be translated into an event. */
    void quarantine(SourcePosition position, String eventId, String reasonCode, String detail,
                    Integer payloadBytes, String payloadSha256);
}
