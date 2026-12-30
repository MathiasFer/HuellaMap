package org.huellamap.reports.organization;

import org.huellamap.reports.organization.OrganizationReportService.InvalidReport;
import org.huellamap.reports.organization.OrganizationReportService.KeyReused;
import org.huellamap.reports.organization.OrganizationReportService.Outcome;
import org.huellamap.reports.organization.OrganizationReportService.RowError;
import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/** Only for the Organization Service. SecurityConfig refuses every other account. */
@RestController
public class OrganizationReportController {
    private final OrganizationReportService reports;

    public OrganizationReportController(OrganizationReportService reports) {
        this.reports = reports;
    }

    /** 201 when it is created and 200 when the key already had it. The body only has the identifier. */
    @PostMapping("/api/reports/organization-reports")
    public ResponseEntity<Map<String, UUID>> create(@RequestHeader("Idempotency-Key") UUID key, @RequestBody OrganizationReportRequest request) {
        List<RowError> missing = new ArrayList<>();
        if (request.publisherId() == null) missing.add(new RowError("publisherId", "REQUIRED"));
        if (request.organizationId() == null) missing.add(new RowError("organizationId", "REQUIRED"));
        if (request.report() == null) missing.add(new RowError("report", "REQUIRED"));
        if (!missing.isEmpty()) {
            throw new InvalidReport(missing);
        }
        Outcome outcome = reports.create(key, request);
        return ResponseEntity.status(outcome.created() ? HttpStatus.CREATED : HttpStatus.OK).body(Map.of("id", outcome.id()));
    }

    @ExceptionHandler(InvalidReport.class)
    ProblemDetail invalid(InvalidReport exception) {
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(HttpStatus.UNPROCESSABLE_ENTITY, "The report is not valid.");
        problem.setProperty("code", "INVALID_REPORT");
        problem.setProperty("errors", exception.errors());
        return problem;
    }

    @ExceptionHandler(KeyReused.class)
    ProblemDetail reused() {
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(HttpStatus.CONFLICT, "The key was used for another content.");
        problem.setProperty("code", "IDEMPOTENCY_KEY_REUSED");
        return problem;
    }
}
