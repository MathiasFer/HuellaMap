package org.huellamap.search.application.port.out;

import org.huellamap.search.application.InvalidReportEventException;
import org.huellamap.search.application.SourcePosition;
import org.huellamap.search.application.SourcePosition.SourcePartition;
import org.huellamap.search.domain.ReportEvent;

import java.util.List;
import java.util.Map;

/** Replayable log of Reports events, read from the beginning by a named, resumable reader. */
public interface ReportEventLog {

    ReplaySession open(String readerName);

    /** Current end offset (next offset to be written) of every partition. */
    Map<SourcePartition, Long> endOffsets();

    interface ReplaySession extends AutoCloseable {

        /** The next events in log order; empty when none arrived within the poll interval. */
        List<Delivery> poll();

        /** Durably records that every delivered event was handled. */
        void commit();

        /** Next offset to read for every partition of the log. */
        Map<SourcePartition, Long> positions();

        @Override
        void close();
    }

    /** Exactly one of {@code event} and {@code failure} is set. */
    record Delivery(SourcePosition position, ReportEvent event, InvalidReportEventException failure,
                    int payloadBytes, String payloadSha256) {
    }
}
