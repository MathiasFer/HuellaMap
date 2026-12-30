package org.huellamap.reports.organization;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.validation.ConstraintViolation;
import jakarta.validation.Validator;
import org.huellamap.reports.api.CreateReportRequest;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;

@Service
public class OrganizationReportService {
    static final String NOTE = "Created from an organization batch";

    /** @param created false when the key already had this report */
    public record Outcome(UUID id, boolean created) {
    }

    /** The key was used for another content. */
    public static class KeyReused extends RuntimeException {
    }

    public static class InvalidReport extends RuntimeException {
        private final transient List<RowError> errors;

        InvalidReport(List<RowError> errors) {
            super("Invalid report", null, false, false);
            this.errors = errors;
        }

        public List<RowError> errors() {
            return errors;
        }
    }

    private record Stored(String content, UUID reportId) {
    }

    private final JdbcTemplate jdbc;
    private final ReportRepository reports;
    private final ObjectMapper json;
    private final Validator validator;
    private final Duration expiration;

    public OrganizationReportService(JdbcTemplate jdbc, ReportRepository reports, ObjectMapper json, Validator validator,
                                     @Value("${huellamap.reports.default-expiration-days:30}") long expirationDays) {
        this.jdbc = jdbc;
        this.reports = reports;
        // Without the empty fields, so that a field added in the future does not change the hash of a retry.
        this.json = json.copy().setSerializationInclusion(JsonInclude.Include.NON_NULL);
        this.validator = validator;
        this.expiration = Duration.ofDays(expirationDays);
    }

    /** The key, the report and its event are stored together or not at all. */
    @Transactional
    public Outcome create(UUID key, OrganizationReportRequest request) {
        // The second of two equal calls waits here until the first one ends.
        jdbc.query("SELECT pg_advisory_xact_lock(hashtextextended(?, 81))", row -> {
        }, key.toString());
        String content = hash(request);
        List<Stored> stored = jdbc.query("SELECT content_sha256, report_id FROM organization_report WHERE idempotency_key = ?",
                (row, index) -> new Stored(row.getString(1), row.getObject(2, UUID.class)), key);
        if (!stored.isEmpty()) {
            if (!stored.getFirst().content().equals(content)) {
                throw new KeyReused();
            }
            return new Outcome(stored.getFirst().reportId(), false);
        }
        // After looking for the key: a retry of a report whose date already passed must still find it.
        CreateReportRequest report = request.report();
        List<RowError> errors = check(report);
        if (!errors.isEmpty()) {
            throw new InvalidReport(errors);
        }
        UUID id = reports.create(request.publisherId(), report, List.of(),
                report.validUntil() == null ? Instant.now().plus(expiration) : report.validUntil()).id();
        jdbc.update("UPDATE report_status_history SET note = ? WHERE report_id = ?", NOTE, id);
        jdbc.update("INSERT INTO organization_report (idempotency_key, content_sha256, report_id, organization_id) VALUES (?, ?, ?, ?)",
                key, content, id, request.organizationId());
        return new Outcome(id, true);
    }

    /** What the request means, so that the order of the fields or a null field do not make it different. */
    private String hash(OrganizationReportRequest request) {
        try {
            byte[] text = json.writeValueAsString(request).getBytes(StandardCharsets.UTF_8);
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text));
        } catch (JsonProcessingException | NoSuchAlgorithmException exception) {
            throw new IllegalStateException(exception);
        }
    }

    /** The rules of a normal report, and no photo. */
    private List<RowError> check(CreateReportRequest report) {
        List<RowError> errors = new ArrayList<>();
        for (ConstraintViolation<CreateReportRequest> violation : validator.validate(report)) {
            String field = violation.getPropertyPath().iterator().next().getName();
            errors.add(new RowError(field, code(violation)));
        }
        int location = (report.latitude() == null ? 0 : 1) + (report.longitude() == null ? 0 : 1)
                + (report.locationAccuracyMeters() == null ? 0 : 1);
        if (location != 0 && location != 3) {
            errors.add(new RowError("latitude", "LOCATION_INCOMPLETE"));
        }
        if (report.publishImage()) {
            errors.add(new RowError("publishImage", "NOT_ALLOWED"));
        }
        return errors;
    }

    private static String code(ConstraintViolation<?> violation) {
        return switch (violation.getConstraintDescriptor().getAnnotation().annotationType().getSimpleName()) {
            case "NotNull", "NotBlank" -> "REQUIRED";
            case "Size" -> violation.getInvalidValue() instanceof List<?> values && values.isEmpty() ? "REQUIRED" : "TOO_LONG";
            case "DecimalMin", "DecimalMax" -> "OUT_OF_RANGE";
            case "Future" -> "IN_THE_PAST";
            default -> "INVALID";
        };
    }

    /** The same shape as the errors of a row in the Organization Service. It never has the value. */
    public record RowError(String field, String code) {
    }
}
