package org.huellamap.search.domain;

import org.huellamap.search.support.Reports;
import org.junit.jupiter.api.Test;

import java.lang.reflect.RecordComponent;
import java.time.Instant;
import java.util.Arrays;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class ReportDocumentTest {

    @Test
    void storesOnlyApproximatedCoordinates() {
        ReportDocument document = Reports.document(UUID.randomUUID());

        assertThat(document.location()).isEqualTo(new GeoLocation(-0.181, -78.485));
    }

    @Test
    void publicModelHasNoOwnerOrStorageFields() {
        List<String> fields = Arrays.stream(ReportDocument.class.getRecordComponents())
                .map(RecordComponent::getName).toList();

        assertThat(fields).doesNotContain("publisherId", "actorId", "objectKey", "locationAccuracyMeters", "closureReason");
    }

    @Test
    void visibilityFollowsReportsPublicRule() {
        ReportDocument document = Reports.document(UUID.randomUUID());

        assertThat(document.isPubliclyVisibleAt(Instant.parse("2030-01-01T00:00:00Z"))).isTrue();
        assertThat(document.isPubliclyVisibleAt(Reports.VALID_UNTIL)).isFalse();
    }

    @Test
    void normalizesBlankOptionalText() {
        ReportDocument base = Reports.document(UUID.randomUUID());
        ReportDocument document = new ReportDocument(base.id(), base.type(), base.species(), base.sex(), " Grande ",
                base.ageRange(), "  ", base.colors(), base.description(), null, "", base.status(),
                base.validUntil(), base.createdAt(), base.updatedAt(), null);

        assertThat(document.size()).isEqualTo("Grande");
        assertThat(document.breed()).isNull();
        assertThat(document.locality()).isNull();
        assertThat(document.images()).isEmpty();
    }

    @Test
    void enforcesReportsLimits() {
        ReportDocument base = Reports.document(UUID.randomUUID());

        assertThatThrownBy(() -> new ReportDocument(base.id(), base.type(), base.species(), base.sex(), base.size(),
                base.ageRange(), base.breed(), List.of(), base.description(), null, null, base.status(),
                base.validUntil(), base.createdAt(), base.updatedAt(), List.of()))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new ReportDocument(base.id(), base.type(), base.species(), base.sex(), base.size(),
                base.ageRange(), base.breed(), base.colors(), "x".repeat(2001), null, null, base.status(),
                base.validUntil(), base.createdAt(), base.updatedAt(), List.of()))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new ReportDocument.PublicImage(UUID.randomUUID(), "image/gif"))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new GeoLocation(91, 0)).isInstanceOf(IllegalArgumentException.class);
    }
}
