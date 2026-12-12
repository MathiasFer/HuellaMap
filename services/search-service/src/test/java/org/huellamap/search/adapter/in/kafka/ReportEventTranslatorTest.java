package org.huellamap.search.adapter.in.kafka;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.huellamap.search.application.InvalidReportEventException;
import org.huellamap.search.domain.GeoLocation;
import org.huellamap.search.domain.ReportChange;
import org.huellamap.search.domain.ReportDocument;
import org.huellamap.search.domain.ReportEvent;
import org.huellamap.search.support.EventFixtures;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class ReportEventTranslatorTest {
    private static final String REPORT = "3c9e1f20-7a4b-4c1d-8e2f-5a6b7c8d9e01";
    private final ReportEventTranslator translator = new ReportEventTranslator(new ObjectMapper());

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({
            "v1,created", "v1,updated", "v1,closed",
            "v2,created", "v2,updated", "v2,closed", "v2,snapshot"
    })
    void consumesSharedContractFixtures(String version, String event) throws Exception {
        var path = java.nio.file.Path.of("../../contracts/events/reports", version, event + ".json");
        var mapper = new ObjectMapper();
        var root = mapper.readTree(java.nio.file.Files.readString(path));
        var translated = new ReportEventTranslator(mapper).translate(root.path("aggregateId").asText(), root.toString());
        assertThat(translated.change()).isInstanceOf(
                version.equals("v2") && !event.equals("closed") && !event.equals("snapshot")
                        ? org.huellamap.search.domain.ReportChange.Upsert.class
                        : event.equals("closed") || event.equals("snapshot")
                            ? org.huellamap.search.domain.ReportChange.Remove.class
                            : org.huellamap.search.domain.ReportChange.Skip.class);
    }

    @Test
    void schema2CreatedBecomesPublicUpsert() {
        ReportEvent event = translator.translate(REPORT, EventFixtures.raw("v2/report-created.json"));

        assertThat(event.aggregateVersion()).isZero();
        assertThat(event.change()).isInstanceOf(ReportChange.Upsert.class);
        ReportDocument document = ((ReportChange.Upsert) event.change()).document();
        assertThat(document.id()).isEqualTo(UUID.fromString(REPORT));
        assertThat(document.colors()).containsExactly("Negro", "Blanco");
        assertThat(document.locality()).isEqualTo("Iñaquito");
        assertThat(document.location()).isEqualTo(new GeoLocation(-0.181, -78.485));
        // The fixture's image omits publicDisplay (optional in the proposed v2 schema); Search only
        // indexes images with an explicit true, so it is dropped. Pending contract coordination.
        assertThat(document.images()).isEmpty();
    }

    @Test
    void schema2UpdatedDropsImagesNotApprovedForDisplay() {
        ReportEvent event = translator.translate(REPORT, EventFixtures.raw("v2/report-updated.json"));

        ReportDocument document = ((ReportChange.Upsert) event.change()).document();
        assertThat(event.aggregateVersion()).isEqualTo(1L);
        assertThat(document.images()).extracting(ReportDocument.PublicImage::contentType).containsExactly("image/jpeg");
    }

    @Test
    void preciseCoordinatesInTheEventAreApproximated() {
        ObjectNode event = EventFixtures.snapshot("ReportUpdated", UUID.randomUUID(), 1);
        EventFixtures.report(event).put("latitude", -0.1812345).put("longitude", -78.4856789);

        ReportEvent translated = translator.translate(null, EventFixtures.text(event));

        assertThat(((ReportChange.Upsert) translated.change()).document().location())
                .isEqualTo(new GeoLocation(-0.181, -78.486));
    }

    @Test
    void closedEventsAreRemovals() {
        ReportEvent v2 = translator.translate(REPORT, EventFixtures.raw("v2/report-closed.json"));
        ReportEvent v1 = translator.translate(REPORT, EventFixtures.raw("v1/report-closed.json"));

        assertThat(v2.change()).isEqualTo(new ReportChange.Remove(UUID.fromString(REPORT)));
        assertThat(v2.aggregateVersion()).isEqualTo(2L);
        assertThat(v1.change()).isEqualTo(new ReportChange.Remove(UUID.fromString(REPORT)));
        assertThat(v1.aggregateVersion()).isNull();
    }

    @ParameterizedTest
    @ValueSource(strings = {"v1/report-created.json", "v1/report-updated.json"})
    void schema1SnapshotEventsAreSkippedBecauseTheyCarryNoState(String fixture) {
        ReportEvent event = translator.translate(REPORT, EventFixtures.raw(fixture));

        assertThat(event.change()).isInstanceOf(ReportChange.Skip.class);
        assertThat(event.aggregateVersion()).isNull();
    }

    @Test
    void snapshotOfAClosedReportRemovesIt() {
        UUID id = UUID.randomUUID();
        ObjectNode event = EventFixtures.snapshot("ReportSnapshot", id, 4);
        EventFixtures.report(event).put("status", "CLOSED");

        assertThat(translator.translate(null, EventFixtures.text(event)).change())
                .isEqualTo(new ReportChange.Remove(id));
    }

    @Test
    void unknownEventTypesAndFieldsAreTolerated() {
        ObjectNode event = EventFixtures.snapshot("ReportImageAdded", UUID.randomUUID(), 2);
        event.put("traceId", "abc");
        EventFixtures.report(event).put("futureField", true);

        assertThat(translator.translate(null, EventFixtures.text(event)).change()).isInstanceOf(ReportChange.Skip.class);
        ObjectNode known = EventFixtures.snapshot("ReportUpdated", UUID.randomUUID(), 2);
        EventFixtures.report(known).put("futureField", true);
        assertThat(translator.translate(null, EventFixtures.text(known)).change()).isInstanceOf(ReportChange.Upsert.class);
    }

    @Test
    void rejectsBrokenMessagesWithStableReasonCodes() {
        UUID id = UUID.randomUUID();
        assertReason(null, "not json", "INVALID_JSON");
        assertReason(null, "", "EMPTY_MESSAGE");
        assertReason(null, "[1,2]", "INVALID_JSON");
        assertReason(UUID.randomUUID().toString(), EventFixtures.text(EventFixtures.snapshot("ReportUpdated", id, 1)), "KEY_MISMATCH");

        ObjectNode noVersion = EventFixtures.snapshot("ReportUpdated", id, 1);
        ((ObjectNode) noVersion.get("payload")).remove("aggregateVersion");
        assertReason(null, EventFixtures.text(noVersion), "MISSING_FIELD");

        ObjectNode future = EventFixtures.snapshot("ReportUpdated", id, 1);
        ((ObjectNode) future.get("payload")).put("schemaVersion", 3);
        assertReason(null, EventFixtures.text(future), "UNSUPPORTED_SCHEMA_VERSION");

        ObjectNode otherReport = EventFixtures.snapshot("ReportUpdated", id, 1);
        EventFixtures.report(otherReport).put("id", UUID.randomUUID().toString());
        assertReason(null, EventFixtures.text(otherReport), "INVALID_SNAPSHOT");

        ObjectNode badSpecies = EventFixtures.snapshot("ReportUpdated", id, 1);
        EventFixtures.report(badSpecies).put("species", "DRAGON");
        assertReason(null, EventFixtures.text(badSpecies), "INVALID_SNAPSHOT");

        ObjectNode halfLocation = EventFixtures.snapshot("ReportUpdated", id, 1);
        EventFixtures.report(halfLocation).putNull("longitude");
        assertReason(null, EventFixtures.text(halfLocation), "INVALID_SNAPSHOT");

        ObjectNode badId = EventFixtures.snapshot("ReportUpdated", id, 1);
        badId.put("eventId", "nope");
        assertReason(null, EventFixtures.text(badId), "INVALID_FIELD");
    }

    @ParameterizedTest
    @ValueSource(strings = {"2.5", "2.0", "\"2\"", "true", "0", "-1", "99999999999"})
    void schemaVersionMustBeAPositiveInteger(String value) throws Exception {
        ObjectNode event = EventFixtures.snapshot("ReportUpdated", UUID.randomUUID(), 1);
        ((ObjectNode) event.get("payload")).set("schemaVersion", new ObjectMapper().readTree(value));

        assertReason(null, EventFixtures.text(event), "INVALID_SCHEMA_VERSION");
    }

    @Test
    void onlyImagesWithExplicitPublicDisplayTrueAreIndexed() throws Exception {
        ObjectNode event = EventFixtures.snapshot("ReportUpdated", UUID.randomUUID(), 1);
        com.fasterxml.jackson.databind.node.ArrayNode images = EventFixtures.report(event).putArray("images");
        String[] flags = {"true", "false", null, "\"true\"", "1", "null"};
        for (String flag : flags) {
            ObjectNode image = images.addObject().put("id", UUID.randomUUID().toString()).put("contentType", "image/jpeg");
            if (flag != null) {
                image.set("publicDisplay", new ObjectMapper().readTree(flag));
            }
        }

        ReportDocument document = ((ReportChange.Upsert) translator.translate(null, EventFixtures.text(event)).change()).document();

        assertThat(document.images()).hasSize(1);
        assertThat(document.images().get(0).id().toString()).isEqualTo(images.get(0).get("id").asText());
    }

    @Test
    void anyNonPublicSnapshotIsAVersionedRemovalNotATerminalClosure() {
        UUID id = UUID.randomUUID();
        for (String status : List.of("CLOSED", "REMOVED")) {
            ObjectNode event = EventFixtures.snapshot("ReportUpdated", id, 7);
            EventFixtures.report(event).put("status", status);

            ReportEvent translated = translator.translate(null, EventFixtures.text(event));

            assertThat(translated.change()).isEqualTo(new ReportChange.Remove(id));
            assertThat(translated.aggregateVersion()).isEqualTo(7L);
        }
    }

    @Test
    void allContractFixturesAreUnderstood() {
        for (String fixture : List.of("v1/report-created.json", "v1/report-updated.json", "v1/report-closed.json",
                "v2/report-created.json", "v2/report-updated.json", "v2/report-closed.json")) {
            assertThat(translator.translate(REPORT, EventFixtures.raw(fixture)).reportId()).isEqualTo(UUID.fromString(REPORT));
        }
    }

    private void assertReason(String key, String message, String reason) {
        assertThatThrownBy(() -> translator.translate(key, message))
                .isInstanceOfSatisfying(InvalidReportEventException.class,
                        exception -> assertThat(exception.reasonCode()).isEqualTo(reason));
    }
}
