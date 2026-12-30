package org.huellamap.organizations.application;

import org.huellamap.organizations.adapter.out.persistence.JobStore;
import org.huellamap.organizations.adapter.out.persistence.JobStore.Batch;
import org.huellamap.organizations.adapter.out.persistence.JobStore.BatchStatus;
import org.huellamap.organizations.adapter.out.persistence.OrganizationStore;
import org.huellamap.organizations.adapter.out.persistence.WorkStore;
import org.huellamap.organizations.adapter.out.persistence.WorkStore.Item;
import org.huellamap.organizations.config.OrganizationProperties;
import org.huellamap.organizations.domain.Caller;
import org.huellamap.organizations.domain.Refusal;
import org.huellamap.organizations.domain.Refusal.Code;
import org.huellamap.organizations.domain.ReportRow;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * Reports in bulk. The account that uploads the file owns the reports, and the organization goes with them.
 * Every row has a key that never changes, so repeating a message, a request or a whole batch creates nothing new.
 */
public class BatchService {
    private static final Logger LOGGER = LoggerFactory.getLogger(BatchService.class);
    private final Access access;
    private final OrganizationStore organizations;
    private final JobStore jobs;
    private final WorkStore work;
    private final Quotas quotas;
    private final WebhookService webhooks;
    private final Ports.Files files;
    private final Ports.Reports reports;
    private final TransactionTemplate transaction;
    private final OrganizationProperties properties;

    public BatchService(Access access, OrganizationStore organizations, JobStore jobs, WorkStore work, Quotas quotas,
                        WebhookService webhooks, Ports.Files files, Ports.Reports reports,
                        TransactionTemplate transaction, OrganizationProperties properties) {
        this.access = access;
        this.organizations = organizations;
        this.jobs = jobs;
        this.work = work;
        this.quotas = quotas;
        this.webhooks = webhooks;
        this.files = files;
        this.reports = reports;
        this.transaction = transaction;
        this.properties = properties;
    }

    /** The caller chooses the identifier. Repeating it with the same file returns the same batch. */
    public Batch submit(UUID organization, UUID id, byte[] content, Caller caller) {
        access.operator(organization, caller);
        if (!properties.batches().enabled()) {
            throw new Refusal(Code.BATCHES_UNAVAILABLE);
        }
        String sha256 = Hashes.sha256(content);
        Batch existing = jobs.batch(organization, id).orElse(null);
        if (existing != null && !existing.sha256().equals(sha256)) {
            throw new Refusal(Code.BATCH_CONFLICT);
        }
        if (existing != null && existing.status() != BatchStatus.FAILED && existing.status() != BatchStatus.CANCELLED) {
            return existing;
        }
        BatchFile file = existing == null ? BatchFile.read(content, properties.timeZone()) : null;
        String key = "batches/" + organization + "/" + UUID.randomUUID() + ".csv";
        files.put(key, content, "text/csv");
        boolean stored = false;
        try {
            stored = Boolean.TRUE.equals(transaction.execute(status -> {
                organizations.lock(organization);
                // Again, now that a suspension or a removal cannot happen in between.
                access.operator(organization, caller);
                return existing == null ? create(organization, id, sha256, key, file, caller) : restart(existing, key);
            }));
        } finally {
            if (!stored) {
                files.delete(key);
            }
        }
        Batch batch = jobs.batch(organization, id).orElseThrow(() -> new Refusal(Code.DUPLICATE_FILE));
        if (!batch.sha256().equals(sha256)) {
            throw new Refusal(Code.BATCH_CONFLICT);
        }
        return batch;
    }

    private boolean create(UUID organization, UUID id, String sha256, String key, BatchFile file, Caller caller) {
        if (!jobs.insertBatch(organization, id, caller.accountId(), sha256, key)) {
            return false;
        }
        quotas.consume(organization, Quotas.Kind.BATCHES, 1);
        quotas.consume(organization, Quotas.Kind.BATCH_ROWS, file.valid().size());
        file.valid().keySet().forEach(row -> jobs.insertRow(organization, id, row, List.of()));
        file.invalid().forEach((row, errors) -> jobs.insertRow(organization, id, row, errors));
        if (file.valid().isEmpty()) {
            close(organization, id, BatchStatus.COMPLETED);
        } else {
            work.add(WorkStore.Kind.BATCH, organization, id);
        }
        return true;
    }

    private boolean restart(Batch batch, String key) {
        boolean restarted = jobs.restartBatch(batch.organizationId(), batch.id(), key);
        if (restarted) {
            work.add(WorkStore.Kind.BATCH, batch.organizationId(), batch.id());
            if (batch.objectKey() != null) {
                files.delete(batch.objectKey());
            }
        }
        return restarted;
    }

    public Batch get(UUID organization, UUID id, Caller caller) {
        access.operator(organization, caller);
        return jobs.batch(organization, id).orElseThrow(() -> new Refusal(Code.NOT_FOUND));
    }

    public List<Batch> list(UUID organization, int page, int size, Caller caller) {
        access.operator(organization, caller);
        return jobs.batches(organization, page, size);
    }

    public List<JobStore.RowResult> rows(UUID organization, UUID id, String status, int page, int size, Caller caller) {
        get(organization, id, caller);
        return jobs.rows(organization, id, status, page, size);
    }

    // ---- Worker ------------------------------------------------------------------------------

    /** Creates the pending rows. A message of an old attempt finds that it is not the current one and stops. */
    public void process(UUID organization, UUID id, int delivery) {
        Item item = new Item(WorkStore.Kind.BATCH, organization, id, delivery, 0);
        if (!work.extend(item, properties.work().lease())) {
            return;
        }
        try {
            Batch batch = jobs.batch(organization, id).orElseThrow();
            jobs.batchStatus(organization, id, BatchStatus.PROCESSING);
            Map<Integer, ReportRow> rows = BatchFile.read(files.get(batch.objectKey()), properties.timeZone()).valid();
            for (int number : jobs.pendingRows(organization, id)) {
                if (!access.stillAllowed(organization, batch.submittedBy())) {
                    finish(item, BatchStatus.CANCELLED);
                    return;
                }
                // A row that was valid at the upload may have expired while it waited.
                ReportRow row = rows.get(number);
                Ports.Reports.Result result = row == null
                        ? new Ports.Reports.Result(null, List.of(new org.huellamap.organizations.domain.RowError(null, "NO_LONGER_VALID")))
                        : reports.create(rowKey(organization, id, number), batch.submittedBy(), organization, row);
                boolean current = Boolean.TRUE.equals(transaction.execute(status -> {
                    if (!work.extend(item, properties.work().lease())) {
                        return false;
                    }
                    jobs.rowDone(organization, id, number, result.reportId(), result.errors());
                    return true;
                }));
                if (!current) {
                    return;
                }
            }
            finish(item, BatchStatus.COMPLETED);
        } catch (RuntimeException exception) {
            int failures = work.failed(item, properties.work().firstRetry());
            LOGGER.warn("Batch {} stopped ({}), failure {}", id, exception.getClass().getSimpleName(), failures);
            if (failures >= properties.work().maxFailures()) {
                finish(item, BatchStatus.FAILED);
            }
        }
    }

    static UUID rowKey(UUID organization, UUID batch, int row) {
        return UUID.nameUUIDFromBytes((organization + "/" + batch + "/" + row).getBytes(StandardCharsets.UTF_8));
    }

    private void finish(Item item, BatchStatus status) {
        transaction.executeWithoutResult(ignored -> {
            if (work.finish(item)) {
                close(item.organizationId(), item.targetId(), status);
            }
        });
    }

    private void close(UUID organization, UUID id, BatchStatus status) {
        jobs.batchStatus(organization, id, status);
        Batch batch = jobs.batch(organization, id).orElseThrow();
        Map<String, Object> summary = new java.util.LinkedHashMap<>();
        summary.put("batchId", id);
        summary.put("status", status.name());
        summary.put("total", batch.total());
        summary.put("created", batch.created());
        summary.put("rejected", batch.rejected());
        webhooks.enqueue(organization, "batch.finished", summary);
    }
}
