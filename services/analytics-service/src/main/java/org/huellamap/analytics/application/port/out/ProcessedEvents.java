package org.huellamap.analytics.application.port.out;

import org.huellamap.analytics.application.SourcePosition;
import org.huellamap.analytics.domain.ProcessingOutcome;
import org.huellamap.analytics.domain.ReportEvent;

import java.util.Optional;
import java.util.UUID;

/** Inbox of processed event ids: the idempotent-consumer record. */
public interface ProcessedEvents {

    Optional<ProcessingOutcome> find(UUID eventId);

    /** Records the outcome; returns false if the event id was already recorded. */
    boolean record(ReportEvent event, SourcePosition position, ProcessingOutcome outcome);

    /** Forgets an outcome so that a repaired event can be decided again. */
    void forget(UUID eventId);
}
