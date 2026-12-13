package org.huellamap.analytics.application.port.out;

import java.util.function.Supplier;

/** Transaction boundary for the application layer. */
public interface UnitOfWork {

    /** Runs the work atomically: everything it writes is committed together or not at all. */
    <T> T execute(Supplier<T> work);

    /** Runs read-only work on one consistent snapshot, so composed indicators agree with each other. */
    <T> T read(Supplier<T> work);
}
