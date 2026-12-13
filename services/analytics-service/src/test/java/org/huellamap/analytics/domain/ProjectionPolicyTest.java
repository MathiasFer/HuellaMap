package org.huellamap.analytics.domain;

import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

class ProjectionPolicyTest {
    private static final UUID REPORT = UUID.randomUUID();
    private static final Instant CREATED = Instant.parse("2026-11-01T10:00:00Z");
    private static final Instant VALID = Instant.parse("2027-11-01T10:00:00Z");

    private static ReportAttributes attributes(Species species, String locality) {
        return new ReportAttributes(ReportType.LOST, species, Sex.FEMALE, SizeCategory.MEDIUM, AgeCategory.ADULT,
                locality, CREATED, VALID, DataLevel.FULL);
    }

    private static ReportEvent v2(long version, ReportAttributes attributes, Lifecycle lifecycle) {
        return new ReportEvent(UUID.randomUUID(), REPORT, "ReportUpdated", 2, version, attributes, lifecycle);
    }

    private static ReportEvent closedV2(long version, ClosureReason reason) {
        return new ReportEvent(UUID.randomUUID(), REPORT, "ReportClosed", 2, version, null, Lifecycle.closedFor(reason));
    }

    private static ReportEvent v1Created() {
        return new ReportEvent(UUID.randomUUID(), REPORT, "ReportCreated", 1, null,
                ReportAttributes.minimal(ReportType.LOST, Species.DOG, CREATED), Lifecycle.published());
    }

    private static ReportEvent v1Closed(ClosureReason reason) {
        return new ReportEvent(UUID.randomUUID(), REPORT, "ReportClosed", 1, null, null, Lifecycle.closedFor(reason));
    }

    private static ReportFacts apply(ReportFacts facts, ReportEvent event) {
        ProjectionPolicy.Decision decision = ProjectionPolicy.decide(facts, event);
        return decision.next();
    }

    @Test
    void newerVersionReplacesTheCategorySoTheReportMovesBetweenGroups() {
        ReportFacts facts = apply(ReportFacts.empty(REPORT), v2(0, attributes(Species.DOG, "Iñaquito"), Lifecycle.published()));

        ProjectionPolicy.Decision decision = ProjectionPolicy.decide(facts,
                v2(1, attributes(Species.CAT, "Cumbayá"), Lifecycle.published()));

        assertThat(decision.outcome()).isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(decision.next().attributes().species()).isEqualTo(Species.CAT);
        assertThat(decision.next().attributes().locality()).isEqualTo("Cumbayá");
        assertThat(decision.next().attributesVersion()).isEqualTo(1);
    }

    @Test
    void olderVersionIsStaleAndChangesNothing() {
        ReportFacts facts = apply(ReportFacts.empty(REPORT), v2(3, attributes(Species.CAT, "Cumbayá"), Lifecycle.published()));

        ProjectionPolicy.Decision decision = ProjectionPolicy.decide(facts,
                v2(2, attributes(Species.DOG, "Iñaquito"), Lifecycle.published()));

        assertThat(decision.outcome()).isEqualTo(ProcessingOutcome.STALE);
        assertThat(decision.next()).isEqualTo(facts);
    }

    @Test
    void sameVersionWithSameContentIsUnchangedAndWithOtherContentIsAConflict() {
        ReportFacts facts = apply(ReportFacts.empty(REPORT), v2(1, attributes(Species.DOG, "Iñaquito"), Lifecycle.published()));

        // Locality comparison is case and accent insensitive; free-text size maps to the same category.
        assertThat(ProjectionPolicy.decide(facts, v2(1, attributes(Species.DOG, "  INAQUITO "), Lifecycle.published()))
                .outcome()).isEqualTo(ProcessingOutcome.UNCHANGED);
        ProjectionPolicy.Decision conflict = ProjectionPolicy.decide(facts,
                v2(1, attributes(Species.CAT, "Iñaquito"), Lifecycle.published()));
        assertThat(conflict.outcome()).isEqualTo(ProcessingOutcome.CONFLICT);
        assertThat(conflict.next()).isEqualTo(facts);
        assertThat(conflict.detail()).contains("v1", "classification").doesNotContain("CAT");
    }

    @Test
    void closureBeforeCreationKeepsTheClosureAndStillFillsTheClassification() {
        ReportFacts facts = apply(ReportFacts.empty(REPORT), closedV2(1, ClosureReason.REUNITED));
        assertThat(facts.attributes()).isNull();

        ProjectionPolicy.Decision decision = ProjectionPolicy.decide(facts,
                v2(0, attributes(Species.DOG, "Iñaquito"), Lifecycle.published()));

        assertThat(decision.outcome()).isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(decision.next().attributes().species()).isEqualTo(Species.DOG);
        assertThat(decision.next().lifecycle().status()).isEqualTo(ReportStatus.CLOSED);
        assertThat(decision.next().lifecycle().reason()).isEqualTo(ClosureReason.REUNITED);
    }

    @Test
    void snapshotOfAClosedReportAddsTheClosureTimeToTheSameVersion() {
        ReportFacts facts = apply(apply(ReportFacts.empty(REPORT),
                v2(0, attributes(Species.DOG, "Iñaquito"), Lifecycle.published())), closedV2(1, ClosureReason.ADOPTED));
        Instant closedAt = Instant.parse("2026-11-03T10:00:00Z");

        ProjectionPolicy.Decision decision = ProjectionPolicy.decide(facts,
                v2(1, attributes(Species.DOG, "Iñaquito"), new Lifecycle(ReportStatus.CLOSED, null, closedAt)));

        assertThat(decision.outcome()).isEqualTo(ProcessingOutcome.APPLIED);
        assertThat(decision.next().lifecycle()).isEqualTo(new Lifecycle(ReportStatus.CLOSED, ClosureReason.ADOPTED, closedAt));
        // Delivered again: nothing new.
        assertThat(ProjectionPolicy.decide(decision.next(), v2(1, attributes(Species.DOG, "Iñaquito"),
                new Lifecycle(ReportStatus.CLOSED, null, closedAt))).outcome()).isEqualTo(ProcessingOutcome.UNCHANGED);
    }

    @Test
    void sameVersionWithAnotherStatusOrReasonIsAConflict() {
        ReportFacts closed = apply(ReportFacts.empty(REPORT), closedV2(2, ClosureReason.REUNITED));

        assertThat(ProjectionPolicy.decide(closed, closedV2(2, ClosureReason.EXPIRED)).outcome())
                .isEqualTo(ProcessingOutcome.CONFLICT);
        assertThat(ProjectionPolicy.decide(closed, v2(2, attributes(Species.DOG, null), Lifecycle.published())).outcome())
                .as("published at the version that closed it").isEqualTo(ProcessingOutcome.CONFLICT);
    }

    @Test
    void removalIsALifecycleChangeAndALaterVersionCanPublishAgain() {
        ReportFacts removed = apply(apply(ReportFacts.empty(REPORT),
                v2(0, attributes(Species.DOG, "Iñaquito"), Lifecycle.published())), closedV2(1, ClosureReason.REMOVED));
        assertThat(removed.lifecycle().status()).isEqualTo(ReportStatus.REMOVED);

        ReportFacts republished = apply(removed, v2(2, attributes(Species.DOG, "Iñaquito"), Lifecycle.published()));

        assertThat(republished.lifecycle().status()).isEqualTo(ReportStatus.PUBLISHED);
    }

    @Test
    void schema1CreationAndClosureFillUnknownFactsInAnyOrder() {
        ReportFacts inOrder = apply(apply(ReportFacts.empty(REPORT), v1Created()), v1Closed(ClosureReason.EXPIRED));
        ReportFacts reversed = apply(apply(ReportFacts.empty(REPORT), v1Closed(ClosureReason.EXPIRED)), v1Created());

        assertThat(inOrder).isEqualTo(reversed);
        assertThat(inOrder.lifecycle().reason()).isEqualTo(ClosureReason.EXPIRED);
        assertThat(inOrder.attributes().level()).isEqualTo(DataLevel.MINIMAL);
        assertThat(inOrder.attributesVersion()).isNull();
    }

    @Test
    void schema1RedeliveryWithANewIdIsUnchangedAndAContradictionIsAConflict() {
        ReportFacts closed = apply(apply(ReportFacts.empty(REPORT), v1Created()), v1Closed(ClosureReason.REUNITED));

        ProjectionPolicy.Decision recreated = ProjectionPolicy.decide(closed, v1Created());
        assertThat(recreated.outcome()).isEqualTo(ProcessingOutcome.UNCHANGED);
        assertThat(recreated.next()).as("a creation never reopens a closure").isEqualTo(closed);
        assertThat(ProjectionPolicy.decide(closed, v1Closed(ClosureReason.REUNITED)).outcome())
                .isEqualTo(ProcessingOutcome.UNCHANGED);
        assertThat(ProjectionPolicy.decide(closed, v1Closed(ClosureReason.ADOPTED)).outcome())
                .isEqualTo(ProcessingOutcome.CONFLICT);
    }

    @Test
    void schema2SupersedesSchema1AndSchema1NeverOverwritesSchema2() {
        ReportFacts minimal = apply(ReportFacts.empty(REPORT), v1Created());
        ReportFacts full = apply(minimal, v2(0, attributes(Species.CAT, "Iñaquito"), Lifecycle.published()));
        assertThat(full.attributes().level()).isEqualTo(DataLevel.FULL);

        assertThat(ProjectionPolicy.decide(full, v1Created()).outcome()).isEqualTo(ProcessingOutcome.STALE);
        assertThat(ProjectionPolicy.decide(full, v1Closed(ClosureReason.REUNITED)).outcome())
                .as("a schema 1 closure cannot be ordered against versioned facts").isEqualTo(ProcessingOutcome.STALE);
    }

    @Test
    void eventsWithoutFactsAreSkipped() {
        ReportEvent update = new ReportEvent(UUID.randomUUID(), REPORT, "ReportUpdated", 1, null, null, null);

        assertThat(ProjectionPolicy.decide(ReportFacts.empty(REPORT), update).outcome()).isEqualTo(ProcessingOutcome.SKIPPED);
    }
}
