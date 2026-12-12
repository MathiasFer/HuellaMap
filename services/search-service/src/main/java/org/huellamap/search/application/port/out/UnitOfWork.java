package org.huellamap.search.application.port.out;

import java.util.function.Supplier;

/** Transaction boundary, kept out of the application service to keep it framework-free. */
public interface UnitOfWork {
    <T> T execute(Supplier<T> work);
}
