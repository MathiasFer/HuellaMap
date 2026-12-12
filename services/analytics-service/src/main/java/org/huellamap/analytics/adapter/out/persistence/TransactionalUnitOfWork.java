package org.huellamap.analytics.adapter.out.persistence;

import org.huellamap.analytics.application.port.out.UnitOfWork;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.function.Supplier;

public class TransactionalUnitOfWork implements UnitOfWork {
    private final TransactionTemplate writes;
    private final TransactionTemplate reads;

    public TransactionalUnitOfWork(PlatformTransactionManager transactions) {
        this.writes = new TransactionTemplate(transactions);
        this.reads = new TransactionTemplate(transactions);
        // REPEATABLE READ in PostgreSQL is a snapshot: every query of a dashboard sees the same data.
        this.reads.setReadOnly(true);
        this.reads.setIsolationLevel(TransactionDefinition.ISOLATION_REPEATABLE_READ);
    }

    @Override
    public <T> T execute(Supplier<T> work) {
        return writes.execute(status -> work.get());
    }

    @Override
    public <T> T read(Supplier<T> work) {
        return reads.execute(status -> work.get());
    }
}
