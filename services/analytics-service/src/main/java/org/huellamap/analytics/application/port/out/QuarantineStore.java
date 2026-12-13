package org.huellamap.analytics.application.port.out;

import org.huellamap.analytics.application.QuarantinedEvent;

import java.util.List;
import java.util.Optional;

/** Persistent quarantine of rejected events (no message bodies). */
public interface QuarantineStore {

    /** Stores the entry; an entry for the same position and reason is kept only once. */
    void store(QuarantinedEvent event);

    Optional<QuarantinedEvent> find(long id);

    List<QuarantinedEvent> list(QuarantinedEvent.Status status, int limit);

    long countOpen();

    void recordAttempt(long id, String outcome);

    void resolve(long id, QuarantinedEvent.Status status, String resolution);
}
