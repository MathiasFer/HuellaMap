package org.huellamap.organizations.adapter.in.web;

import io.swagger.v3.oas.annotations.Operation;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.huellamap.organizations.adapter.in.web.Requests.ExportRequest;
import org.huellamap.organizations.adapter.in.web.Requests.WebhookRequest;
import org.huellamap.organizations.adapter.in.web.Responses.BatchResponse;
import org.huellamap.organizations.adapter.in.web.Responses.ExportResponse;
import org.huellamap.organizations.adapter.in.web.Responses.WebhookResponse;
import org.huellamap.organizations.adapter.out.persistence.JobStore;
import org.huellamap.organizations.application.Access;
import org.huellamap.organizations.application.BatchService;
import org.huellamap.organizations.application.ExportService;
import org.huellamap.organizations.application.Quotas;
import org.huellamap.organizations.application.WebhookService;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RequestPart;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/** What an approved organization can do. Every use case checks the role, the membership and the approval. */
@RestController
@RequestMapping("/api/organizations/{organizationId}")
public class OperationController {
    enum RowStatus {PENDING, CREATED, REJECTED}

    private final Access access;
    private final BatchService batches;
    private final ExportService exports;
    private final WebhookService webhooks;
    private final Quotas quotas;

    public OperationController(Access access, BatchService batches, ExportService exports, WebhookService webhooks, Quotas quotas) {
        this.access = access;
        this.batches = batches;
        this.exports = exports;
        this.webhooks = webhooks;
        this.quotas = quotas;
    }

    @PutMapping(path = "/batches/{batchId}", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    @ResponseStatus(HttpStatus.ACCEPTED)
    @Operation(summary = "Sends a CSV of up to 500 reports. Repeating the identifier with the same file is safe.")
    BatchResponse submit(@PathVariable UUID organizationId, @PathVariable UUID batchId, @RequestPart("file") MultipartFile file,
                         Authentication caller) throws IOException {
        return BatchResponse.of(batches.submit(organizationId, batchId, file.getBytes(), Callers.of(caller)));
    }

    @GetMapping("/batches")
    List<BatchResponse> batches(@PathVariable UUID organizationId, @RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page,
                                @RequestParam(defaultValue = "20") @Min(1) @Max(100) int size, Authentication caller) {
        return batches.list(organizationId, page, size, Callers.of(caller)).stream().map(BatchResponse::of).toList();
    }

    @GetMapping("/batches/{batchId}")
    BatchResponse batch(@PathVariable UUID organizationId, @PathVariable UUID batchId, Authentication caller) {
        return BatchResponse.of(batches.get(organizationId, batchId, Callers.of(caller)));
    }

    @GetMapping("/batches/{batchId}/rows")
    List<JobStore.RowResult> rows(@PathVariable UUID organizationId, @PathVariable UUID batchId,
                                  @RequestParam(required = false) RowStatus status,
                                  @RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page,
                                  @RequestParam(defaultValue = "100") @Min(1) @Max(500) int size, Authentication caller) {
        return batches.rows(organizationId, batchId, status == null ? null : status.name(), page, size, Callers.of(caller));
    }

    @PostMapping("/exports")
    @ResponseStatus(HttpStatus.ACCEPTED)
    ExportResponse export(@PathVariable UUID organizationId, @Valid @RequestBody ExportRequest request, Authentication caller) {
        return ExportResponse.of(exports.request(organizationId, request.filters(), Callers.of(caller)));
    }

    @GetMapping("/exports")
    List<ExportResponse> exports(@PathVariable UUID organizationId, @RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page,
                                 @RequestParam(defaultValue = "20") @Min(1) @Max(100) int size, Authentication caller) {
        return exports.list(organizationId, page, size, Callers.of(caller)).stream().map(ExportResponse::of).toList();
    }

    @GetMapping("/exports/{exportId}")
    ExportResponse export(@PathVariable UUID organizationId, @PathVariable UUID exportId, Authentication caller) {
        return ExportResponse.of(exports.get(organizationId, exportId, Callers.of(caller)));
    }

    @GetMapping("/exports/{exportId}/items")
    ExportService.Page items(@PathVariable UUID organizationId, @PathVariable UUID exportId,
                             @RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page,
                             @RequestParam(defaultValue = "100") @Min(1) @Max(500) int size, Authentication caller) {
        return exports.items(organizationId, exportId, page, size, Callers.of(caller));
    }

    @GetMapping(path = "/exports/{exportId}/file", produces = "text/csv")
    ResponseEntity<byte[]> file(@PathVariable UUID organizationId, @PathVariable UUID exportId, Authentication caller) {
        return ResponseEntity.ok().contentType(MediaType.parseMediaType("text/csv;charset=UTF-8"))
                .cacheControl(CacheControl.noStore())
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"huellamap-" + exportId + ".csv\"")
                .header("X-Content-Type-Options", "nosniff")
                .body(exports.csv(organizationId, exportId, Callers.of(caller)));
    }

    @GetMapping("/quota")
    Map<Quotas.Kind, Quotas.Usage> quota(@PathVariable UUID organizationId, Authentication caller) {
        access.operator(organizationId, Callers.of(caller));
        return quotas.today(organizationId);
    }

    @PutMapping("/webhook")
    @Operation(summary = "Saves the address and returns a new secret, which is not shown again.")
    WebhookResponse webhook(@PathVariable UUID organizationId, @Valid @RequestBody WebhookRequest request, Authentication caller) {
        return new WebhookResponse(webhooks.configure(organizationId, request.url(), Callers.of(caller)));
    }

    @DeleteMapping("/webhook")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void removeWebhook(@PathVariable UUID organizationId, Authentication caller) {
        webhooks.remove(organizationId, Callers.of(caller));
    }
}
