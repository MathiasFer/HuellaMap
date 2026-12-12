package org.huellamap.search.adapter.out.persistence;

import org.huellamap.search.application.port.out.UnitOfWork;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.function.Supplier;

/** Runs application work in one database transaction. */
public class TransactionalUnitOfWork implements UnitOfWork {
    private final TransactionTemplate transactions;

    public TransactionalUnitOfWork(TransactionTemplate transactions) {
        this.transactions = transactions;
    }

    @Override
    public <T> T execute(Supplier<T> work) {
        return transactions.execute(status -> work.get());
    }
}
