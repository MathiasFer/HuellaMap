package org.huellamap.reports.external;

import org.huellamap.reports.external.AssessedPost.Action;
import org.huellamap.reports.external.AssessedPost.Proposal;
import org.huellamap.reports.external.AssessedPost.Result;

import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.TreeSet;

/**
 * What Reports would do with a post. It repeats the checks instead of trusting the recommendation, and one doubt is
 * enough for a review. The result is stored always; acting on it also needs automatic publication to be enabled.
 */
record PublicationPolicy(double minimumConfidence, double minimumRelevance, Duration maximumAge) {
    /** Change it with any rule, because the evaluation compares versions. */
    static final String VERSION = "1";

    record Evaluation(Action action, List<String> reasons) {
    }

    /** @param targetOpen whether the report that the post repeats is open and has the same type */
    Evaluation evaluate(AssessedPost post, boolean targetOpen, Instant now) {
        var reasons = new TreeSet<>(post.reasons());
        reasons.remove("policy_disabled"); // it is about the switch and not about the post
        Proposal animal = post.proposal();
        if (animal.type() == null) reasons.add("unknown_type");
        if (animal.typeConfidence() < minimumConfidence) reasons.add("low_confidence");
        if (post.result() == Result.PROBABLE_DUPLICATE) reasons.add("suspected_duplicate");
        boolean repeated = post.result() == Result.EXACT_DUPLICATE;
        if (repeated) {
            if (!targetOpen) reasons.add("duplicate_not_available");
            if (post.matches().stream().anyMatch(match -> match.result() == Result.EXACT_DUPLICATE && !match.conflicts().isEmpty())) {
                reasons.add("contradictory_evidence");
            }
        } else {
            if (animal.species() == null) reasons.add("unknown_species");
            if (animal.speciesConfidence() < minimumConfidence) reasons.add("low_confidence");
            if (!animal.relevant() || animal.relevance() < minimumRelevance) reasons.add("low_relevance");
            if (animal.latitude() == null) reasons.add("unknown_location");
            if (animal.description() == null || animal.description().isBlank()) reasons.add("unknown_description");
            if (ContactData.in(animal.description()) || ContactData.in(animal.locality())) reasons.add("possible_contact_data");
            if (post.postedAt().isBefore(now.minus(maximumAge))) reasons.add("old_post");
            if (post.postedAt().isAfter(now.plus(Duration.ofHours(1)))) reasons.add("invalid_date");
        }
        Action action = !reasons.isEmpty() ? Action.REVIEW : repeated ? Action.ADD_SOURCE : Action.PUBLISH;
        return new Evaluation(action, List.copyOf(reasons));
    }
}
