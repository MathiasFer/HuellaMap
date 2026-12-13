package org.huellamap.analytics.application.port.out;

import org.huellamap.analytics.domain.ReportFacts;

import java.util.UUID;

/** Repository of the per-report projection. */
public interface ReportFactsStore {

    /**
     * Returns the report's facts ({@link ReportFacts#empty} when unknown) and locks them until the
     * surrounding transaction ends, so two writers of the same report are serialized.
     */
    ReportFacts lock(UUID reportId);

    void save(ReportFacts facts);
}
