package org.huellamap.reports.external;

import com.fasterxml.jackson.annotation.JsonInclude;
import org.huellamap.reports.external.AssessedPost.Action;
import org.huellamap.reports.external.AssessedPost.Match;
import org.huellamap.reports.external.AssessedPost.Proposal;
import org.huellamap.reports.external.AssessedPost.Result;
import org.huellamap.reports.external.AssessedPost.Source;
import org.huellamap.reports.external.AssessedPost.Target;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/** A stored post, as an administrator sees it. */
@JsonInclude(JsonInclude.Include.NON_NULL)
public record ExternalPost(UUID postId, int revision, State state, boolean needsReview, Result result, Target duplicateOf,
                           Action policyAction, String policyVersion, List<String> reasons, List<Match> matches,
                           Map<String, String> versions, Proposal proposal, List<Source> sources, Instant postedAt,
                           UUID reportId, Instant receivedAt, Instant updatedAt, List<Decision> decisions) {

    public enum State {PENDING, PUBLISHED, SOURCE_ADDED, REJECTED, WITHDRAWN}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record Decision(String action, int revision, UUID reportId, boolean automatic, UUID actorId, String note, Instant createdAt) {
    }

    ExternalPost with(List<Decision> all) {
        return new ExternalPost(postId, revision, state, needsReview, result, duplicateOf, policyAction, policyVersion, reasons,
                matches, versions, proposal, sources, postedAt, reportId, receivedAt, updatedAt, all);
    }
}
