package org.huellamap.organizations.adapter.in.web;

import org.huellamap.organizations.adapter.out.persistence.JobStore;
import org.huellamap.organizations.domain.Organization;
import org.huellamap.organizations.domain.OrganizationStatus;

import java.time.Instant;
import java.util.UUID;

final class Responses {
    private Responses() {
    }

    record OrganizationResponse(UUID id, String name, Organization.Kind kind, String locality, String website, String about,
                                OrganizationStatus status, boolean webhookConfigured, Instant createdAt) {
        static OrganizationResponse of(Organization organization) {
            return new OrganizationResponse(organization.id(), organization.name(), organization.kind(),
                    organization.locality(), organization.website(), organization.about(), organization.status(),
                    organization.webhookUrl() != null, organization.createdAt());
        }
    }

    record InvitationResponse(String code, int validDays) {
    }

    record WebhookResponse(String secret) {
    }

    record BatchResponse(UUID id, JobStore.BatchStatus status, UUID submittedBy, int total, int created, int rejected,
                         int pending, Instant createdAt, Instant finishedAt) {
        static BatchResponse of(JobStore.Batch batch) {
            return new BatchResponse(batch.id(), batch.status(), batch.submittedBy(), batch.total(), batch.created(),
                    batch.rejected(), batch.total() - batch.created() - batch.rejected(), batch.createdAt(), batch.finishedAt());
        }
    }

    record ExportResponse(UUID id, JobStore.ExportStatus status, UUID requestedBy, JobStore.Filters filters, Integer items,
                          boolean truncated, Instant createdAt, Instant finishedAt) {
        static ExportResponse of(JobStore.Export export) {
            return new ExportResponse(export.id(), export.status(), export.requestedBy(), export.filters(), export.items(),
                    export.truncated(), export.createdAt(), export.finishedAt());
        }
    }
}
