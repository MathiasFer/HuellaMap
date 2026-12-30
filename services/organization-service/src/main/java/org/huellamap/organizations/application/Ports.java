package org.huellamap.organizations.application;

import org.huellamap.organizations.domain.ReportRow;
import org.huellamap.organizations.domain.RowError;

import java.net.URI;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** What the use cases need from other systems. */
public interface Ports {

    /** Reports stays the only owner of reports. The same key always means the same report. */
    interface Reports {
        /** The result of one row. Anything temporary is an exception, and the row is tried again. */
        record Result(UUID reportId, List<RowError> errors) {
        }

        Result create(UUID key, UUID publisherId, UUID organizationId, ReportRow row);
    }

    /** The public answer of Search: active reports, newest first. */
    interface PublicReports {
        record Report(UUID id, String type, String species, String sex, String size, String ageRange, String breed,
                      List<String> colors, String locality, Double latitude, Double longitude, Instant createdAt,
                      Instant validUntil) {
        }

        record Page(List<Report> items, int totalPages) {
        }

        /** Search does not answer beyond this number of reports. */
        int LAST_PAGE = 199;

        Page newest(List<String> types, List<String> species, String locality, int page);
    }

    interface Files {
        void put(String key, byte[] content, String contentType);

        byte[] get(String key);

        void delete(String key);
    }

    interface BatchQueue {
        /** Returns when the broker has the message, or throws. */
        void send(UUID organizationId, UUID batchId, int delivery);
    }

    interface WebhookTarget {
        /** Whether the receiver answered 2xx. */
        boolean post(URI url, UUID deliveryId, String event, String signature, String body);
    }
}
