package org.huellamap.analytics.application.port.in;

import org.huellamap.analytics.application.RecordFingerprint;
import org.huellamap.analytics.application.SourcePosition;
import org.huellamap.analytics.domain.ProcessingOutcome;
import org.huellamap.analytics.domain.ReportEvent;

import java.util.UUID;

/** Keeps the projection up to date from Reports events. */
public interface ProjectReportEventUseCase {

    /**
     * Applies one event atomically (inbox, facts and quarantine in one transaction). The
     * fingerprint is kept if the event conflicts, so that its repair can be verified.
     */
    ProcessingOutcome project(ReportEvent event, SourcePosition position, RecordFingerprint fingerprint);

    /** Stores a permanently invalid message without its body. */
    void quarantine(SourcePosition position, UUID eventId, UUID reportId, String reasonCode, String detail,
                    RecordFingerprint fingerprint);
}
