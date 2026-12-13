package org.huellamap.analytics.adapter.in.web;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.security.SecurityRequirement;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.Size;
import org.huellamap.analytics.application.QuarantinedEvent;
import org.huellamap.analytics.application.port.in.RepairQuarantineUseCase;
import org.huellamap.analytics.application.port.in.RepairQuarantineUseCase.RepairResult;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

@RestController
@Validated
@RequestMapping("/api/analytics/admin/quarantine")
@Tag(name = "Quarantine", description = "Rejected events, without their content. Requires role ADMIN.")
@SecurityRequirement(name = "bearer")
@ApiErrors.Common
public class QuarantineController {
    private final RepairQuarantineUseCase repair;

    public QuarantineController(RepairQuarantineUseCase repair) {
        this.repair = repair;
    }

    @GetMapping
    @Operation(summary = "List quarantined events by status, oldest first")
    public List<QuarantineEntry> list(@RequestParam(defaultValue = "OPEN") QuarantinedEvent.Status status,
                                      @RequestParam(defaultValue = "50") @Min(1) @Max(200) int limit) {
        return repair.list(status, limit).stream().map(QuarantineEntry::from).toList();
    }

    @PostMapping("/{id}/retry")
    @ApiErrors.QuarantineEntry
    @Operation(summary = "Read the event again from Kafka and project it if it is now processable",
            description = "Safe to repeat: the event goes through the same idempotency and version checks as live "
                    + "events, and only after its SHA-256, event id, aggregate id and version match the entry. "
                    + "Outcomes: REPROCESSED, STILL_REJECTED, NOT_RETAINED (Kafka no longer holds it: only discard), "
                    + "HASH_MISMATCH (other bytes at that offset, e.g. a recreated topic), IDENTITY_MISMATCH, "
                    + "UNVERIFIABLE (no fingerprint: only discard). 503 when Kafka cannot be read now.")
    public RepairResult retry(@PathVariable long id) {
        return repair.retry(id);
    }

    @PostMapping("/{id}/discard")
    @ApiErrors.QuarantineEntry
    @Operation(summary = "Close an entry without processing it")
    public QuarantineEntry discard(@PathVariable long id, @Valid @RequestBody(required = false) DiscardRequest request) {
        return QuarantineEntry.from(repair.discard(id, request == null ? null : request.note()));
    }

    public record DiscardRequest(
            @Size(max = 500, message = "La nota admite hasta 500 caracteres; no incluyas datos personales.")
            String note) {
    }

    /** Coordinates, reason and fingerprint only: the event's content is never stored or returned. */
    public record QuarantineEntry(long id, String topic, int partition, long offset, UUID eventId, UUID reportId,
                                  Long aggregateVersion, String reasonCode, String detail, Integer payloadBytes, String payloadSha256,
                                  String status, int attempts, String lastAttempt, String resolution,
                                  Instant firstSeenAt, Instant resolvedAt) {
        static QuarantineEntry from(QuarantinedEvent event) {
            return new QuarantineEntry(event.id(), event.position().topic(), event.position().partition(),
                    event.position().offset(), event.eventId(), event.reportId(), event.aggregateVersion(),
                    event.reasonCode(), event.detail(),
                    event.payloadBytes(), event.payloadSha256(), event.status().name(), event.attempts(),
                    event.lastAttempt(), event.resolution(), event.firstSeenAt(), event.resolvedAt());
        }
    }
}
