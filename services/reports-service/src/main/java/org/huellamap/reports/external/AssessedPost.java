package org.huellamap.reports.external;

import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Sex;
import org.huellamap.reports.domain.Species;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/** What Reports keeps of a post.assessed message. Quotes, photo references and names of profiles are left out. */
public record AssessedPost(UUID eventId, UUID postId, UUID correlationId, int revision, Result result, Target duplicateOf,
                           List<Match> matches, Action recommendation, List<String> reasons, Map<String, String> versions,
                           Proposal proposal, List<Source> sources, Instant postedAt) {

    public enum Result {EXACT_DUPLICATE, PROBABLE_DUPLICATE, RELATED, NEW}

    public enum Action {PUBLISH, ADD_SOURCE, REVIEW}

    public enum Kind {NATIVE, EXTERNAL}

    public record Target(Kind kind, UUID id) {
    }

    public record Match(Kind kind, UUID id, Result result, double score, List<String> conflicts) {
    }

    /** Null means unknown. The confidences are the ones that the policy needs. */
    public record Proposal(ReportType type, Species species, Sex sex, String size, String ageRange, List<String> colors,
                           String description, String locality, Double latitude, Double longitude,
                           double typeConfidence, double speciesConfidence, boolean relevant, double relevance, int photos) {
    }

    public record Source(String platform, String url, String name, Instant publishedAt) {
    }
}
