package org.huellamap.search.adapter.in.scheduling;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import org.huellamap.search.application.IndexSynchronizer;
import org.huellamap.search.application.port.out.PendingIndexOperations;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;

import java.util.concurrent.atomic.AtomicLong;

/**
 * Recovery sweep for index operations left pending by a crash or an index outage, and the
 * {@code search.index.pending.operations} gauge.
 */
public class IndexSynchronizationJob {
    private static final Logger LOGGER = LoggerFactory.getLogger(IndexSynchronizationJob.class);
    private static final int BATCH = 200;

    private final IndexSynchronizer synchronizer;
    private final PendingIndexOperations operations;
    private final AtomicLong pending = new AtomicLong();

    public IndexSynchronizationJob(IndexSynchronizer synchronizer, PendingIndexOperations operations,
                                   MeterRegistry registry) {
        this.synchronizer = synchronizer;
        this.operations = operations;
        Gauge.builder("search.index.pending.operations", pending, AtomicLong::get)
                .description("Accepted changes not yet confirmed by Elasticsearch").register(registry);
    }

    @Scheduled(fixedDelayString = "${huellamap.search.retry.synchronizer-interval:30s}",
            initialDelayString = "${huellamap.search.retry.synchronizer-interval:30s}")
    public void sweep() {
        try {
            int applied = synchronizer.flushPending(BATCH);
            pending.set(operations.count());
            if (applied > 0) {
                LOGGER.info("Recovered {} pending index operations; {} remain.", applied, pending.get());
            }
        } catch (RuntimeException failure) {
            LOGGER.warn("Index synchronization sweep failed: {}", failure.getClass().getSimpleName());
        }
    }
}
