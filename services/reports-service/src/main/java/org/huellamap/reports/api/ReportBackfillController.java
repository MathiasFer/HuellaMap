package org.huellamap.reports.api;

import org.huellamap.reports.application.port.ReportBackfill;
import org.huellamap.reports.application.port.ReportBackfill.Progress;
import org.huellamap.reports.application.port.ReportBackfill.Scope;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpStatus;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import java.time.temporal.ChronoUnit;
import java.util.UUID;

@RestController
@RequestMapping("/api/reports/admin/backfills")
@PreAuthorize("hasRole('ADMIN')")
@ConditionalOnProperty(name = "huellamap.events.backfill-enabled", havingValue = "true")
public class ReportBackfillController {
    private static final Logger LOGGER = LoggerFactory.getLogger(ReportBackfillController.class);
    private final ReportBackfill repository;

    public ReportBackfillController(ReportBackfill repository) {
        this.repository = repository;
    }

    @PutMapping("/{id}")
    public Progress start(@PathVariable UUID id, @RequestBody Scope scope) {
        var from = scope.createdFrom() == null ? null : scope.createdFrom().truncatedTo(ChronoUnit.MICROS);
        var before = scope.createdBefore() == null ? null : scope.createdBefore().truncatedTo(ChronoUnit.MICROS);
        if (from != null && before != null && !from.isBefore(before)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "createdFrom must precede createdBefore.");
        }
        try {
            Progress progress = repository.start(id, new Scope(scope.reportId(), from, before));
            LOGGER.info("Report backfill {} requested; next batch {}, complete {}", id, progress.nextBatch(),
                    progress.complete());
            return progress;
        } catch (IllegalStateException exception) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, exception.getMessage(), exception);
        }
    }

    @GetMapping("/{id}")
    public Progress get(@PathVariable UUID id) {
        return repository.get(id).orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
    }

    @PostMapping("/{id}/batches/{batch}")
    public Progress advance(@PathVariable UUID id, @PathVariable long batch,
                            @RequestParam(defaultValue = "25") int limit) {
        if (batch < 0 || limit < 1 || limit > 100) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid batch number or size.");
        }
        Progress progress;
        try {
            progress = repository.advance(id, batch, limit)
                    .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
        } catch (IllegalStateException exception) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, exception.getMessage(), exception);
        } catch (DataAccessException exception) {
            LOGGER.warn("Report backfill {} batch {} failed ({}); read progress before retrying.", id, batch,
                    exception.getClass().getSimpleName());
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Backfill database operation failed.");
        }
        LOGGER.info("Report backfill {} batch {} acknowledged; next batch {}, enqueued {}, complete {}",
                id, batch, progress.nextBatch(), progress.enqueuedCount(), progress.complete());
        return progress;
    }
}
