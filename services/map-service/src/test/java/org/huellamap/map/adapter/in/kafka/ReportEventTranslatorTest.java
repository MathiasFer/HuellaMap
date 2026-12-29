package org.huellamap.map.adapter.in.kafka;

import com.fasterxml.jackson.databind.node.ObjectNode;
import org.huellamap.map.application.InvalidReportEventException;
import org.huellamap.map.domain.GeoPoint;
import org.huellamap.map.domain.MapReport;
import org.huellamap.map.domain.ReportEvent;
import org.huellamap.map.support.Events;
import org.huellamap.map.support.FixtureEvent;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.UUID;
import java.util.function.Consumer;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class ReportEventTranslatorTest {
    private final ReportEventTranslator translator = new ReportEventTranslator(Events.JSON);
    private final UUID id = UUID.randomUUID();

    private ReportEvent translate(ObjectNode root) {
        FixtureEvent event = Events.event(root);
        return translator.translate(event.key(), event.json());
    }

    private static MapReport published(ReportEvent event) {
        return ((ReportEvent.Publish) event.change()).report();
    }

    @ParameterizedTest
    @ValueSource(strings = {"created", "updated"})
    void readsTheCanonicalStateEvents(String name) {
        ReportEvent event = translate(Events.contract("v2/" + name + ".json"));
        assertThat(event.version()).isNotNull();
        assertThat(published(event).point()).isNotNull();
        assertThat(published(event).toString()).doesNotContainIgnoringCase("description");
    }

    @Test
    void readsTheCanonicalClosures() {
        ReportEvent closed = translate(Events.contract("v2/closed.json"));
        assertThat(closed.change()).isInstanceOf(ReportEvent.Remove.class);
        assertThat(closed.version()).isNotNull();
        ReportEvent closedSnapshot = translate(Events.contract("v2/snapshot.json"));
        assertThat(closedSnapshot.isSnapshot()).isTrue();
        assertThat(closedSnapshot.change()).isInstanceOf(ReportEvent.Remove.class);
        ReportEvent legacy = translate(Events.contract("v1/closed.json"));
        assertThat(legacy.change()).isInstanceOf(ReportEvent.Remove.class);
        assertThat(legacy.version()).isNull();
        assertThat(translate(Events.contract("v1/created.json")).change()).isInstanceOf(ReportEvent.Ignore.class);
    }

    @Test
    void aSnapshotOfAWithdrawnReportRemovesIt() {
        ObjectNode event = Events.state(id, 3, "ReportSnapshot", -0.18, -78.48);
        Events.report(event).put("status", "REMOVED").remove(java.util.List.of("latitude", "longitude", "type"));
        assertThat(translate(event).change()).isInstanceOf(ReportEvent.Remove.class);
    }

    @Test
    void acceptsReportsWithProvenanceAndUnknownFieldsLikeAnyOther() {
        ObjectNode event = Events.created(id, -0.18, -78.48);
        Events.report(event).put("source", "IMPORTED").putObject("provenance").put("platform", "FACEBOOK");
        assertThat(published(translate(event)).point()).isEqualTo(new GeoPoint(-0.18, -78.48));
        ObjectNode unknown = Events.created(id, 0, 0);
        unknown.put("eventType", "ReportTranslated");
        assertThat(translate(unknown).change()).isInstanceOf(ReportEvent.Ignore.class);
    }

    @Test
    void aReportWithoutPublicLocationIsAcceptedWithoutAPoint() {
        ObjectNode event = Events.created(id, 0, 0);
        Events.report(event).putNull("latitude").remove("longitude");
        assertThat(published(translate(event)).point()).isNull();
    }

    @Test
    void rejectsBrokenEventsWithAStableCodeThatNeverQuotesThem() {
        assertRejected("INVALID_SNAPSHOT", event -> Events.report(event).put("latitude", "secret-value"));
        assertRejected("INVALID_SNAPSHOT", event -> Events.report(event).remove("latitude"));
        assertRejected("INVALID_SNAPSHOT", event -> Events.report(event).put("latitude", 120));
        assertRejected("INVALID_SNAPSHOT", event -> Events.report(event).put("type", "secret-value"));
        assertRejected("INVALID_SNAPSHOT", event -> Events.report(event).put("status", "secret-value"));
        assertRejected("INVALID_SNAPSHOT", event -> Events.report(event).put("id", UUID.randomUUID().toString()));
        assertRejected("INVALID_FIELD", event -> Events.report(event).put("validUntil", "secret-value"));
        assertRejected("MISSING_FIELD", event -> Events.report(event).remove("validUntil"));
        assertRejected("MISSING_FIELD", event -> ((ObjectNode) event.get("payload")).remove("aggregateVersion"));
        assertRejected("UNSUPPORTED_SCHEMA_VERSION", event -> ((ObjectNode) event.get("payload")).put("schemaVersion", 3));
        assertThatThrownBy(() -> translator.translate(null, "{")).isInstanceOf(InvalidReportEventException.class);
        assertThatThrownBy(() -> translator.translate("other", Events.event(Events.created(id, 0, 0)).json()))
                .hasMessageContaining("key");
    }

    private void assertRejected(String code, Consumer<ObjectNode> change) {
        ObjectNode event = Events.created(id, -0.18, -78.48);
        change.accept(event);
        assertThatThrownBy(() -> translate(event)).isInstanceOfSatisfying(InvalidReportEventException.class, exception -> {
            assertThat(exception.reasonCode()).isEqualTo(code);
            assertThat(exception.getMessage()).doesNotContain("secret-value");
        });
    }
}
