package org.huellamap.reports.api;

import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import org.huellamap.reports.domain.ClosureReason;

public record CloseReportRequest(@NotNull ClosureReason reason, @Size(max = 1000) String note) {
}
