package org.huellamap.organizations.adapter.in.work;

import org.huellamap.organizations.adapter.out.persistence.JobStore;
import org.huellamap.organizations.adapter.out.persistence.WorkStore;
import org.huellamap.organizations.adapter.out.persistence.WorkStore.Item;
import org.huellamap.organizations.adapter.out.persistence.WorkStore.Kind;
import org.huellamap.organizations.application.ExportService;
import org.huellamap.organizations.application.Ports;
import org.huellamap.organizations.application.WebhookService;
import org.huellamap.organizations.config.OrganizationProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.Duration;

/** Starts the pending work. Several instances can run it: each item is claimed by one of them. */
@Component
public class WorkScheduler {
    private static final Logger LOGGER = LoggerFactory.getLogger(WorkScheduler.class);
    private static final String EVERY = "${huellamap.organizations.work.poll:1s}";
    private final WorkStore work;
    private final JobStore jobs;
    private final Ports.BatchQueue queue;
    private final Ports.Files files;
    private final ExportService exports;
    private final WebhookService webhooks;
    private final OrganizationProperties properties;

    public WorkScheduler(WorkStore work, JobStore jobs, Ports.BatchQueue queue, Ports.Files files, ExportService exports,
                         WebhookService webhooks, OrganizationProperties properties) {
        this.work = work;
        this.jobs = jobs;
        this.queue = queue;
        this.files = files;
        this.exports = exports;
        this.webhooks = webhooks;
        this.properties = properties;
    }

    @Scheduled(fixedDelayString = EVERY)
    public void sendBatches() {
        if (!properties.batches().enabled()) {
            return;
        }
        for (Item item : work.claim(Kind.BATCH, properties.work().lease(), 10)) {
            try {
                queue.send(item.organizationId(), item.targetId(), item.delivery());
            } catch (RuntimeException exception) {
                LOGGER.warn("Batch {} waits for the broker ({})", item.targetId(), exception.getClass().getSimpleName());
                work.postpone(item, Duration.ofSeconds(10));
            }
        }
    }

    @Scheduled(fixedDelayString = EVERY)
    public void runExports() {
        work.claim(Kind.EXPORT, properties.work().lease(), 1).forEach(exports::process);
    }

    @Scheduled(fixedDelayString = EVERY)
    public void sendWebhooks() {
        work.claim(Kind.WEBHOOK, properties.work().lease(), 5).forEach(webhooks::process);
    }

    @Scheduled(initialDelayString = "PT1M", fixedDelayString = "PT1H")
    public void deleteOldFiles() {
        for (String key : jobs.oldFiles(properties.fileRetention())) {
            files.delete(key);
            jobs.forgetFile(key);
        }
        jobs.purge();
    }
}
