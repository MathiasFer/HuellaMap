package org.huellamap.organizations.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Info;
import org.huellamap.organizations.adapter.out.persistence.JobStore;
import org.huellamap.organizations.adapter.out.persistence.OrganizationStore;
import org.huellamap.organizations.adapter.out.persistence.WorkStore;
import org.huellamap.organizations.application.Access;
import org.huellamap.organizations.application.BatchService;
import org.huellamap.organizations.application.ExportService;
import org.huellamap.organizations.application.OrganizationService;
import org.huellamap.organizations.application.Ports;
import org.huellamap.organizations.application.Quotas;
import org.huellamap.organizations.application.WebhookService;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.transaction.support.TransactionTemplate;

/** Wires the use cases to their adapters. */
@Configuration
public class ServiceConfiguration {
    @Bean
    Access access(OrganizationStore store) {
        return new Access(store);
    }

    @Bean
    OrganizationService organizationService(OrganizationStore store, Access access) {
        return new OrganizationService(store, access);
    }

    @Bean
    Quotas quotas(JobStore jobs, OrganizationProperties properties) {
        return new Quotas(jobs, properties.quotas(), properties.timeZone());
    }

    @Bean
    WebhookService webhookService(Access access, OrganizationStore organizations, JobStore jobs, WorkStore work,
                                  Ports.WebhookTarget target, TransactionTemplate transaction,
                                  OrganizationProperties properties, ObjectMapper json) {
        return new WebhookService(access, organizations, jobs, work, target, transaction, properties, json);
    }

    @Bean
    BatchService batchService(Access access, OrganizationStore organizations, JobStore jobs, WorkStore work, Quotas quotas,
                              WebhookService webhooks, Ports.Files files, Ports.Reports reports,
                              TransactionTemplate transaction, OrganizationProperties properties) {
        return new BatchService(access, organizations, jobs, work, quotas, webhooks, files, reports, transaction, properties);
    }

    @Bean
    ExportService exportService(Access access, OrganizationStore organizations, JobStore jobs, WorkStore work, Quotas quotas,
                                WebhookService webhooks, Ports.Files files, Ports.PublicReports search,
                                TransactionTemplate transaction, OrganizationProperties properties, ObjectMapper json) {
        return new ExportService(access, organizations, jobs, work, quotas, webhooks, files, search, transaction,
                properties, json);
    }

    @Bean
    OpenAPI openApi() {
        return new OpenAPI().info(new Info().title("HuellaMap Organization Service").version("v1")
                .description("Organizations, their approval and members, reports in bulk and exports. Accounts, sessions "
                        + "and roles belong to Keycloak. The operations of an organization need the ORGANIZATION role, "
                        + "membership and an approved organization."));
    }
}
