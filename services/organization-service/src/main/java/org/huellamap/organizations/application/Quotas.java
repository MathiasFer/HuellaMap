package org.huellamap.organizations.application;

import org.huellamap.organizations.adapter.out.persistence.JobStore;
import org.huellamap.organizations.config.OrganizationProperties;
import org.huellamap.organizations.domain.Refusal;
import org.huellamap.organizations.domain.Refusal.Code;

import java.time.Duration;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

/** Daily limits shared by all the members of an organization. */
public class Quotas {
    public enum Kind {BATCHES, BATCH_ROWS, EXPORTS}

    public record Usage(int used, int limit) {
    }

    private final JobStore jobs;
    private final Map<Kind, Integer> limits;
    private final ZoneId zone;

    public Quotas(JobStore jobs, OrganizationProperties.Quotas quotas, ZoneId zone) {
        this.jobs = jobs;
        this.limits = Map.of(Kind.BATCHES, quotas.batchesPerDay(), Kind.BATCH_ROWS, quotas.rowsPerDay(),
                Kind.EXPORTS, quotas.exportsPerDay());
        this.zone = zone;
    }

    /** Inside the transaction of the operation, so that a refused one spends nothing. */
    void consume(UUID organization, Kind kind, int amount) {
        if (amount > 0 && !jobs.consume(organization, LocalDate.now(zone), kind.name(), amount, limits.get(kind))) {
            throw new Refusal(Code.QUOTA_EXCEEDED);
        }
    }

    public Map<Kind, Usage> today(UUID organization) {
        Map<Kind, Usage> usage = new LinkedHashMap<>();
        for (Kind kind : Kind.values()) {
            usage.put(kind, new Usage(jobs.used(organization, LocalDate.now(zone), kind.name()), limits.get(kind)));
        }
        return usage;
    }

    /** Until the next day, when the count starts again. */
    public Duration reset() {
        ZonedDateTime now = ZonedDateTime.now(zone);
        return Duration.between(now, now.toLocalDate().plusDays(1).atStartOfDay(zone));
    }
}
