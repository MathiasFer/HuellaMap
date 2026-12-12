package org.huellamap.analytics.adapter.in.kafka;

import com.fasterxml.jackson.databind.node.ObjectNode;
import org.huellamap.analytics.application.InvalidReportEventException;
import org.huellamap.analytics.domain.AgeCategory;
import org.huellamap.analytics.domain.ClosureReason;
import org.huellamap.analytics.domain.DataLevel;
import org.huellamap.analytics.domain.ReportEvent;
import org.huellamap.analytics.domain.ReportStatus;
import org.huellamap.analytics.domain.SizeCategory;
import org.huellamap.analytics.domain.Species;
import org.huellamap.analytics.support.Events;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class ReportEventTranslatorTest {
    private final ReportEventTranslator translator = new ReportEventTranslator(Events.JSON);

    private ReportEvent translate(ObjectNode root) {
        return translator.translate(root.get("aggregateId").asText(), root.toString());
    }

    private InvalidReportEventException rejection(String key, String message) {
        try {
            translator.translate(key, message);
        } catch (InvalidReportEventException exception) {
            return exception;
        }
        throw new AssertionError("Expected the event to be rejected");
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({
            "v1,created", "v1,updated", "v1,closed",
            "v2,created", "v2,updated", "v2,closed", "v2,snapshot"
    })
    void consumesSharedContractFixtures(String version, String event) throws Exception {
        var path = java.nio.file.Path.of("../../contracts/events/reports", version, event + ".json");
        var mapper = new com.fasterxml.jackson.databind.ObjectMapper();
        var root = mapper.readTree(java.nio.file.Files.readString(path));
        var translated = new ReportEventTranslator(mapper).translate(root.path("aggregateId").asText(), root.toString());
        if (event.equals("closed") || event.equals("snapshot")) {
            assertThat(translated.lifecycle().reason()).isEqualTo(org.huellamap.analytics.domain.ClosureReason.REUNITED);
            assertThat(translated.lifecycle().closedAt()).isEqualTo(
                    version.equals("v2") ? java.time.Instant.parse("2026-12-01T10:15:00Z") : null);
        }
    }

    @Test
    void v1CreationGivesMinimalFactsAndUsesTheBusinessCreationTime() {
        ReportEvent event = translate(Events.contract("v1/report-created.json"));

        assertThat(event.schemaVersion()).isEqualTo(1);
        assertThat(event.aggregateVersion()).isNull();
        assertThat(event.attributes().level()).isEqualTo(DataLevel.MINIMAL);
        assertThat(event.attributes().locality()).isNull();
        assertThat(event.attributes().createdAt())
                .isEqualTo(Instant.parse(Events.contract("v1/report-created.json").get("payload").get("createdAt").asText()));
        assertThat(event.lifecycle().status()).isEqualTo(ReportStatus.PUBLISHED);
    }

    @Test
    void v1UpdateCarriesNoFactsAndV1ClosureCarriesOnlyTheReason() {
        assertThat(translate(Events.contract("v1/report-updated.json")).carriesFacts()).isFalse();

        ReportEvent closed = translate(Events.contract("v1/report-closed.json"));
        assertThat(closed.attributes()).isNull();
        assertThat(closed.lifecycle().status()).isEqualTo(ReportStatus.CLOSED);
        assertThat(closed.lifecycle().closedAt()).as("occurredAt is publication time, never closure time").isNull();
    }

    @Test
    void v2SnapshotGivesFullCategorisedFactsAndTheVersion() {
        ReportEvent event = translate(Events.contract("v2/report-created.json"));

        assertThat(event.aggregateVersion()).isZero();
        assertThat(event.attributes().level()).isEqualTo(DataLevel.FULL);
        assertThat(event.attributes().species()).isEqualTo(Species.DOG);
        assertThat(event.attributes().size()).isEqualTo(SizeCategory.MEDIUM);
        assertThat(event.attributes().age()).isEqualTo(AgeCategory.ADULT);
        assertThat(event.attributes().locality()).isEqualTo("Iñaquito");
    }

    @Test
    void v2ClosedSnapshotUsesUpdatedAtAsTheClosureTime() {
        ObjectNode root = Events.contract("v2/report-updated.json");
        ObjectNode report = (ObjectNode) root.get("payload").get("report");
        report.put("status", "CLOSED").put("updatedAt", "2026-12-05T08:00:00Z");

        ReportEvent event = translate(root);

        assertThat(event.lifecycle().status()).isEqualTo(ReportStatus.CLOSED);
        assertThat(event.lifecycle().reason()).isNull();
        assertThat(event.lifecycle().closedAt()).isEqualTo(Instant.parse("2026-12-05T08:00:00Z"));
    }

    @Test
    void v2ClosureCarriesTheReasonAndVersion() {
        ReportEvent event = translate(Events.contract("v2/report-closed.json"));

        assertThat(event.aggregateVersion()).isNotNull();
        assertThat(event.lifecycle().reason()).isIn((Object[]) ClosureReason.values());
    }

    @Test
    void unknownEventTypesAreToleratedWithoutFacts() {
        ObjectNode root = Events.contract("v2/report-created.json");
        root.put("eventType", "ReportImageAdded");
        ((ObjectNode) root.get("payload")).remove("aggregateVersion");

        ReportEvent event = translate(root);

        assertThat(event.carriesFacts()).isFalse();
    }

    @ParameterizedTest
    @ValueSource(strings = {"2.5", "2.0", "0", "\"2\"", "3"})
    void schemaVersionMustBeAKnownInteger(String value) {
        String json = Events.contract("v2/report-created.json").toString()
                .replace("\"schemaVersion\":2", "\"schemaVersion\":" + value);
        String key = Events.contract("v2/report-created.json").get("aggregateId").asText();

        InvalidReportEventException exception = rejection(key, json);

        assertThat(exception.reasonCode()).isIn("INVALID_SCHEMA_VERSION", "UNSUPPORTED_SCHEMA_VERSION");
    }

    @Test
    void malformedOrMismatchedEventsAreRejectedPermanently() {
        ObjectNode root = Events.contract("v2/report-created.json");
        String key = root.get("aggregateId").asText();

        assertThat(rejection(key, "{not json").reasonCode()).isEqualTo("INVALID_JSON");
        assertThat(rejection(key, null).reasonCode()).isEqualTo("EMPTY_MESSAGE");
        assertThat(rejection("00000000-0000-4000-8000-000000000000", root.toString()).reasonCode()).isEqualTo("KEY_MISMATCH");
        ((ObjectNode) root.get("payload").get("report")).put("species", "PARROT");
        assertThat(rejection(key, root.toString()).reasonCode()).isEqualTo("INVALID_FIELD");
        ((ObjectNode) root.get("payload")).remove("aggregateVersion");
        assertThatThrownBy(() -> translator.translate(key, root.toString())).isInstanceOf(InvalidReportEventException.class);
    }

    @Test
    void translatedEventsHoldNoPersonalOrDescriptiveData() {
        ReportEvent event = translate(Events.contract("v2/report-created.json"));

        String rendered = event.toString();
        assertThat(rendered).doesNotContain(Events.PUBLISHER, "Perrita", "-78.485", "-0.181", "Mestizo", "Mediano");
    }
}
