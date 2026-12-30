package org.huellamap.reports.organization;

import org.huellamap.reports.api.CreateReportRequest;

import java.util.UUID;

/** @param publisherId the member who uploaded the file. The Organization Service already verified it. */
public record OrganizationReportRequest(UUID publisherId, UUID organizationId, CreateReportRequest report) {
}
