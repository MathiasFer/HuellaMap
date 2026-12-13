package org.huellamap.search.support;

import org.huellamap.search.domain.GeoLocation;
import org.huellamap.search.domain.ReportChange;
import org.huellamap.search.domain.ReportDocument;
import org.huellamap.search.domain.ReportEvent;
import org.huellamap.search.domain.ReportStatus;
import org.huellamap.search.domain.ReportType;
import org.huellamap.search.domain.Sex;
import org.huellamap.search.domain.Species;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** Test data builders for domain objects. */
public final class Reports {
    public static final Instant CREATED = Instant.parse("2026-12-01T10:00:00Z");
    public static final Instant VALID_UNTIL = Instant.parse("2099-01-01T00:00:00Z");

    private Reports() {
    }

    public static ReportDocument document(UUID id) {
        return document(id, "Perro negro con collar rojo", "Iñaquito");
    }

    public static ReportDocument document(UUID id, String description, String locality) {
        return new ReportDocument(id, ReportType.LOST, Species.DOG, Sex.FEMALE, "Mediano", "Adulto", "Mestizo",
                List.of("Negro"), description, new GeoLocation(-0.18123, -78.48456), locality,
                ReportStatus.PUBLISHED, VALID_UNTIL, CREATED, CREATED, List.of());
    }

    public static ReportEvent upsert(UUID reportId, long version) {
        return new ReportEvent(UUID.randomUUID(), "ReportUpdated", version, CREATED,
                new ReportChange.Upsert(document(reportId)));
    }

    public static ReportEvent upsert(UUID reportId, long version, String description) {
        return new ReportEvent(UUID.randomUUID(), "ReportUpdated", version, CREATED,
                new ReportChange.Upsert(document(reportId, description, "Iñaquito")));
    }

    public static ReportEvent republish(UUID reportId, long version) {
        return new ReportEvent(UUID.randomUUID(), ReportEvent.SNAPSHOT_TYPE, version, CREATED,
                new ReportChange.Upsert(document(reportId)));
    }

    /** {@code version == null} is a legacy (schema 1) closure. */
    public static ReportEvent close(UUID reportId, Long version) {
        return new ReportEvent(UUID.randomUUID(), "ReportClosed", version, CREATED,
                new ReportChange.Remove(reportId));
    }

    public static ReportEvent skip(UUID reportId) {
        return new ReportEvent(UUID.randomUUID(), "ReportCreated", null, CREATED,
                new ReportChange.Skip(reportId, "schema 1"));
    }
}
