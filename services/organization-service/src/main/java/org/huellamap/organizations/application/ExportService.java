package org.huellamap.organizations.application;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.commons.csv.CSVFormat;
import org.apache.commons.csv.CSVPrinter;
import org.huellamap.organizations.adapter.out.persistence.JobStore;
import org.huellamap.organizations.adapter.out.persistence.JobStore.Export;
import org.huellamap.organizations.adapter.out.persistence.JobStore.ExportStatus;
import org.huellamap.organizations.adapter.out.persistence.JobStore.Filters;
import org.huellamap.organizations.adapter.out.persistence.OrganizationStore;
import org.huellamap.organizations.adapter.out.persistence.WorkStore;
import org.huellamap.organizations.adapter.out.persistence.WorkStore.Item;
import org.huellamap.organizations.application.Ports.PublicReports;
import org.huellamap.organizations.config.OrganizationProperties;
import org.huellamap.organizations.domain.Caller;
import org.huellamap.organizations.domain.Refusal;
import org.huellamap.organizations.domain.Refusal.Code;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.transaction.support.TransactionTemplate;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * A copy of the reports that are public and active when it is made, read from the public Search API.
 * It has an approved list of fields: no description, photos, publisher or organization.
 */
public class ExportService {
    public record ReportLine(UUID id, String type, String species, String sex, String size, String ageRange, String breed,
                             List<String> colors, String locality, Double latitude, Double longitude,
                             Instant publishedAt, Instant validUntil, String url) {
    }

    public record Page(List<ReportLine> items, int page, int size, int totalItems) {
    }

    private static final Logger LOGGER = LoggerFactory.getLogger(ExportService.class);
    /** Short texts are written by people. One that may hold a phone or an email is left out. */
    private static final Pattern CONTACT = Pattern.compile("@|https?:|www\\.|(?:\\d[\\s().+-]*){7,}", Pattern.CASE_INSENSITIVE);
    private final Access access;
    private final OrganizationStore organizations;
    private final JobStore jobs;
    private final WorkStore work;
    private final Quotas quotas;
    private final WebhookService webhooks;
    private final Ports.Files files;
    private final PublicReports search;
    private final TransactionTemplate transaction;
    private final OrganizationProperties properties;
    private final ObjectMapper json;

    public ExportService(Access access, OrganizationStore organizations, JobStore jobs, WorkStore work, Quotas quotas,
                         WebhookService webhooks, Ports.Files files, PublicReports search,
                         TransactionTemplate transaction, OrganizationProperties properties, ObjectMapper json) {
        this.access = access;
        this.organizations = organizations;
        this.jobs = jobs;
        this.work = work;
        this.quotas = quotas;
        this.webhooks = webhooks;
        this.files = files;
        this.search = search;
        this.transaction = transaction;
        this.properties = properties;
        this.json = json;
    }

    public Export request(UUID organization, Filters filters, Caller caller) {
        if (filters.publishedFrom() != null && filters.publishedTo() != null
                && filters.publishedFrom().isAfter(filters.publishedTo())) {
            throw new Refusal(Code.DATE_ORDER);
        }
        UUID id = UUID.randomUUID();
        transaction.executeWithoutResult(status -> {
            access.operator(organization, caller);
            organizations.lock(organization);
            access.operator(organization, caller);
            quotas.consume(organization, Quotas.Kind.EXPORTS, 1);
            jobs.insertExport(id, organization, caller.accountId(), filters);
            work.add(WorkStore.Kind.EXPORT, organization, id);
        });
        return get(organization, id, caller);
    }

    public Export get(UUID organization, UUID id, Caller caller) {
        access.operator(organization, caller);
        return jobs.export(organization, id).orElseThrow(() -> new Refusal(Code.NOT_FOUND));
    }

    public List<Export> list(UUID organization, int page, int size, Caller caller) {
        access.operator(organization, caller);
        return jobs.exports(organization, page, size);
    }

    public Page items(UUID organization, UUID id, int page, int size, Caller caller) {
        List<ReportLine> lines = lines(organization, id, caller);
        int from = (int) Math.min((long) page * size, lines.size());
        return new Page(lines.subList(from, Math.min(from + size, lines.size())), page, size, lines.size());
    }

    public byte[] csv(UUID organization, UUID id, Caller caller) {
        List<ReportLine> lines = lines(organization, id, caller);
        // The mark makes spreadsheets read the accents correctly.
        StringBuilder text = new StringBuilder("\uFEFF");
        try (CSVPrinter printer = new CSVPrinter(text, CSVFormat.RFC4180)) {
            printer.printRecord("id", "type", "species", "sex", "size", "ageRange", "breed", "colors", "locality",
                    "latitude", "longitude", "publishedAt", "validUntil", "url");
            for (ReportLine line : lines) {
                printer.printRecord(line.id(), line.type(), line.species(), line.sex(), cell(line.size()),
                        cell(line.ageRange()), cell(line.breed()),
                        line.colors() == null ? null : cell(String.join("|", line.colors())), cell(line.locality()),
                        line.latitude(), line.longitude(), line.publishedAt(), line.validUntil(), line.url());
            }
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
        return text.toString().getBytes(StandardCharsets.UTF_8);
    }

    /** A spreadsheet would run a text that starts like a formula. */
    static String cell(String text) {
        return text != null && !text.isEmpty() && "=+-@\t\r\n".indexOf(text.charAt(0)) >= 0 ? "'" + text : text;
    }

    private List<ReportLine> lines(UUID organization, UUID id, Caller caller) {
        Export export = get(organization, id, caller);
        if (export.status() == ExportStatus.EXPIRED) {
            throw new Refusal(Code.EXPORT_EXPIRED);
        }
        if (export.status() != ExportStatus.READY) {
            throw new Refusal(Code.EXPORT_NOT_READY);
        }
        try {
            return json.readValue(files.get(export.objectKey()), new TypeReference<>() { });
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }

    // ---- Worker ------------------------------------------------------------------------------

    public void process(Item item) {
        UUID organization = item.organizationId();
        String key = "exports/" + organization + "/" + UUID.randomUUID() + ".json";
        boolean finished = false;
        try {
            Export export = jobs.export(organization, item.targetId()).orElseThrow();
            if (!access.stillAllowed(organization, export.requestedBy())) {
                finish(item, ExportStatus.CANCELLED, null, null, false);
                return;
            }
            Map<UUID, ReportLine> lines = new LinkedHashMap<>();
            boolean truncated = collect(export.filters(), lines, item);
            files.put(key, json.writeValueAsBytes(lines.values()), "application/json");
            finished = finish(item, ExportStatus.READY, key, lines.size(), truncated);
        } catch (JsonProcessingException exception) {
            throw new IllegalStateException(exception);
        } catch (RuntimeException exception) {
            int failures = work.failed(item, properties.work().firstRetry());
            LOGGER.warn("Export {} stopped ({}), failure {}", item.targetId(), exception.getClass().getSimpleName(), failures);
            if (failures >= properties.work().maxFailures()) {
                finish(item, ExportStatus.FAILED, null, null, false);
            }
        } finally {
            if (!finished) {
                discard(key);
            }
        }
    }

    /** Newest first, until the first day of the period. Returns whether Search stopped before the end. */
    private boolean collect(Filters filters, Map<UUID, ReportLine> lines, Item item) {
        Instant from = filters.publishedFrom() == null ? Instant.MIN
                : filters.publishedFrom().atStartOfDay(properties.timeZone()).toInstant();
        Instant before = filters.publishedTo() == null ? Instant.MAX
                : filters.publishedTo().plusDays(1).atStartOfDay(properties.timeZone()).toInstant();
        for (int number = 0; ; number++) {
            PublicReports.Page page = search.newest(filters.types(), filters.species(), filters.locality(), number);
            for (PublicReports.Report report : page.items()) {
                if (report.createdAt().isBefore(from)) {
                    return false;
                }
                if (report.createdAt().isBefore(before)) {
                    lines.put(report.id(), line(report));
                }
            }
            if (number + 1 >= page.totalPages()) {
                return false;
            }
            if (number == PublicReports.LAST_PAGE) {
                return true;
            }
            if (!work.extend(item, properties.work().lease())) {
                throw new IllegalStateException("Another attempt continued this export");
            }
        }
    }

    private ReportLine line(PublicReports.Report report) {
        return new ReportLine(report.id(), report.type(), report.species(), report.sex(), safe(report.size()),
                safe(report.ageRange()), safe(report.breed()),
                report.colors() == null ? null : report.colors().stream().filter(color -> safe(color) != null).toList(),
                safe(report.locality()), report.latitude(), report.longitude(), report.createdAt(), report.validUntil(),
                properties.webUrl() + "/reports/" + report.id());
    }

    static String safe(String text) {
        return text == null || CONTACT.matcher(text).find() ? null : text;
    }

    private boolean finish(Item item, ExportStatus status, String key, Integer items, boolean truncated) {
        return Boolean.TRUE.equals(transaction.execute(ignored -> {
            if (!work.finish(item)) {
                return false;
            }
            jobs.finishExport(item.targetId(), status, key, items, truncated);
            Map<String, Object> summary = new LinkedHashMap<>();
            summary.put("exportId", item.targetId());
            summary.put("status", status.name());
            summary.put("items", items);
            webhooks.enqueue(item.organizationId(), "export.finished", summary);
            return true;
        }));
    }

    private void discard(String key) {
        try {
            files.delete(key);
        } catch (RuntimeException exception) {
            LOGGER.warn("An unfinished export file could not be deleted ({})", exception.getClass().getSimpleName());
        }
    }
}
