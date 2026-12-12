package org.huellamap.analytics.adapter.in.kafka;

import org.huellamap.analytics.application.InvalidReportEventException;
import org.springframework.dao.DataAccessException;

import java.sql.SQLException;

/**
 * Splits consumer failures into permanent ones, which no retry can fix and are quarantined, and
 * transient ones, which are retried and never let an offset be committed. Anything not known to
 * be permanent is transient: an unexpected bug must hold its partition, not drop events.
 */
public final class FailureClassifier {

    private FailureClassifier() {
    }

    public enum Kind { PERMANENT, TRANSIENT }

    public static Kind kind(Throwable failure) {
        return find(failure, InvalidReportEventException.class) != null ? Kind.PERMANENT : Kind.TRANSIENT;
    }

    /** Low-cardinality label for metrics and health. */
    public static String category(Throwable failure) {
        if (find(failure, InvalidReportEventException.class) != null) {
            return "invalid-event";
        }
        if (find(failure, DataAccessException.class) != null || find(failure, SQLException.class) != null) {
            return "database-unavailable";
        }
        return "unexpected";
    }

    public static <T extends Throwable> T find(Throwable failure, Class<T> type) {
        for (Throwable current = failure; current != null; current = current.getCause()) {
            if (type.isInstance(current)) {
                return type.cast(current);
            }
            if (current.getCause() == current) {
                break;
            }
        }
        return null;
    }
}
