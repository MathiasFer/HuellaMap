package org.huellamap.map.application;

import org.huellamap.map.domain.ProcessingOutcome;
import org.huellamap.map.domain.ReportEvent;

import java.util.UUID;

public interface ProjectReportEventUseCase {
    ProcessingOutcome project(ReportEvent event, SourcePosition position, RecordFingerprint fingerprint);

    void quarantine(SourcePosition position, UUID eventId, UUID reportId, String reasonCode, String detail,
                    RecordFingerprint fingerprint);
}
