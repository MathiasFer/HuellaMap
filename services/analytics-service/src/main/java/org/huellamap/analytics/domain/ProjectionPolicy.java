package org.huellamap.analytics.domain;

import java.util.List;

/**
 * Decides how an event changes a report's facts. Pure function: the caller persists the result.
 *
 * <p>Classification and lifecycle are versioned separately because events carry them separately:
 * a ReportClosed event has a version and a reason but no classification. With a single version,
 * a creation delivered after the closure would be stale and its classification lost; with two,
 * the creation still fills the classification and cannot reopen the report.
 *
 * <p>Ordering rules:
 * <ul>
 *   <li>Schema 2 (versioned): a higher version replaces, a lower one is stale, and the same version
 *       must describe the same content, otherwise it is a conflict and nothing changes.</li>
 *   <li>Schema 1 (no version): it only fills facts that are still unknown, and never replaces
 *       schema 2 facts. Reports switches schemas at one release, so for a given report every
 *       schema 1 event precedes every schema 2 event in the partition.</li>
 *   <li>Schema 1 creation implies PUBLISHED, which never replaces a closure: in Reports a report
 *       is created before anything else happens to it.</li>
 * </ul>
 */
public final class ProjectionPolicy {

    private ProjectionPolicy() {
    }

    public record Decision(ProcessingOutcome outcome, ReportFacts next, String detail) {
    }

    private enum Track { NONE, APPLY, SAME, OLD, CONFLICT }

    public static Decision decide(ReportFacts current, ReportEvent event) {
        if (!event.carriesFacts()) {
            return new Decision(ProcessingOutcome.SKIPPED, current, "The event carries no indicator data.");
        }
        Track attributes = attributesTrack(current, event);
        Track lifecycle = lifecycleTrack(current, event);
        List<Track> tracks = List.of(attributes, lifecycle);

        if (tracks.contains(Track.CONFLICT)) {
            return new Decision(ProcessingOutcome.CONFLICT, current, conflictDetail(event, attributes, lifecycle));
        }
        if (tracks.contains(Track.APPLY)) {
            ReportFacts next = current;
            if (attributes == Track.APPLY) {
                next = next.withAttributes(event.attributes(), event.aggregateVersion());
            }
            if (lifecycle == Track.APPLY) {
                next = next.withLifecycle(nextLifecycle(current, event), lifecycleVersion(current, event));
            }
            return new Decision(ProcessingOutcome.APPLIED, next, null);
        }
        if (tracks.contains(Track.SAME)) {
            return new Decision(ProcessingOutcome.UNCHANGED, current, null);
        }
        return new Decision(ProcessingOutcome.STALE, current, null);
    }

    private static Track attributesTrack(ReportFacts current, ReportEvent event) {
        ReportAttributes incoming = event.attributes();
        if (incoming == null) {
            return Track.NONE;
        }
        if (event.isVersioned()) {
            if (current.attributesVersion() == null) {
                return Track.APPLY; // unknown, or schema 1 facts that a versioned snapshot supersedes
            }
            int order = Long.compare(event.aggregateVersion(), current.attributesVersion());
            if (order != 0) {
                return order > 0 ? Track.APPLY : Track.OLD;
            }
            return incoming.fingerprint().equals(current.attributes().fingerprint()) ? Track.SAME : Track.CONFLICT;
        }
        if (current.attributes() == null) {
            return Track.APPLY;
        }
        if (current.attributesVersion() != null) {
            return Track.OLD;
        }
        return incoming.fingerprint().equals(current.attributes().fingerprint()) ? Track.SAME : Track.CONFLICT;
    }

    private static Track lifecycleTrack(ReportFacts current, ReportEvent event) {
        Lifecycle incoming = event.lifecycle();
        if (incoming == null) {
            return Track.NONE;
        }
        Lifecycle held = current.lifecycle();
        if (event.isVersioned()) {
            if (current.lifecycleVersion() == null) {
                return Track.APPLY; // unknown, or a schema 1 state that precedes every schema 2 event
            }
            int order = Long.compare(event.aggregateVersion(), current.lifecycleVersion());
            if (order != 0) {
                return order > 0 ? Track.APPLY : Track.OLD;
            }
            if (!incoming.compatibleWith(held)) {
                return Track.CONFLICT;
            }
            return held.merge(incoming).equals(held) ? Track.SAME : Track.APPLY;
        }
        if (current.lifecycleVersion() != null) {
            return Track.OLD;
        }
        if (held == null) {
            return Track.APPLY;
        }
        if (incoming.status() == ReportStatus.PUBLISHED) {
            // Creation: it precedes any closure, so it can only confirm a published state.
            return held.status() == ReportStatus.PUBLISHED ? Track.SAME : Track.OLD;
        }
        if (held.status() == ReportStatus.PUBLISHED) {
            return Track.APPLY;
        }
        return incoming.compatibleWith(held) ? Track.SAME : Track.CONFLICT;
    }

    private static Lifecycle nextLifecycle(ReportFacts current, ReportEvent event) {
        Lifecycle held = current.lifecycle();
        boolean sameVersion = event.isVersioned() && current.lifecycleVersion() != null
                && event.aggregateVersion().equals(current.lifecycleVersion());
        return sameVersion ? held.merge(event.lifecycle()) : event.lifecycle();
    }

    private static Long lifecycleVersion(ReportFacts current, ReportEvent event) {
        return event.isVersioned() ? event.aggregateVersion() : current.lifecycleVersion();
    }

    private static String conflictDetail(ReportEvent event, Track attributes, Track lifecycle) {
        String part = attributes == Track.CONFLICT && lifecycle == Track.CONFLICT ? "classification and lifecycle"
                : attributes == Track.CONFLICT ? "classification" : "lifecycle";
        return event.eventType() + " " + (event.isVersioned() ? "v" + event.aggregateVersion() : "(schema 1)")
                + " disagrees with the " + part + " already recorded for the same version.";
    }
}
