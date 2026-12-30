package org.huellamap.reports.external;

import org.huellamap.reports.api.CreateReportRequest;
import org.huellamap.reports.api.ExternalInfo;
import org.huellamap.reports.domain.ClosureReason;
import org.huellamap.reports.domain.ReportType;
import org.huellamap.reports.domain.Sex;
import org.huellamap.reports.external.AssessedPost.Action;
import org.huellamap.reports.external.AssessedPost.Proposal;
import org.huellamap.reports.external.AssessedPost.Result;
import org.huellamap.reports.external.AssessedPost.Source;
import org.huellamap.reports.external.DecisionRequest.Changes;
import org.huellamap.reports.external.ExternalPost.State;
import org.huellamap.reports.infrastructure.ReportRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;

/** Turns assessed posts into reports. Everything about one post happens in one transaction and under its lock. */
@Service
public class ExternalPostService {
    /** Owner of the external reports. No account has it, so only an administrator can edit or close them. */
    static final UUID SYSTEM = new UUID(0, 0);
    static final String UNKNOWN = "No especificado";
    /** The place comes from a text, so the point is the centre of a zone. */
    private static final double ACCURACY_METERS = 2_000;

    private final ExternalPostRepository posts;
    private final ReportRepository reports;
    private final PublicationPolicy policy;
    private final boolean autoPublishAllowed;
    private final Duration expiration;

    public ExternalPostService(ExternalPostRepository posts, ReportRepository reports, ExternalProperties properties,
                               @Value("${huellamap.reports.default-expiration-days:30}") long expirationDays) {
        this.posts = posts;
        this.reports = reports;
        this.policy = new PublicationPolicy(properties.minimumConfidence(), properties.minimumRelevance(), properties.maximumAge());
        this.autoPublishAllowed = properties.autoPublishAllowed();
        this.expiration = Duration.ofDays(expirationDays);
    }

    /** @return false when the message repeats or is older than what is stored */
    @Transactional
    public boolean receive(AssessedPost post) {
        posts.lock(post.postId());
        Optional<ExternalPost> known = posts.find(post.postId());
        if (known.isPresent() && known.get().revision() >= post.revision()) {
            return false;
        }
        State state = known.map(ExternalPost::state).orElse(State.PENDING);
        if (state == State.WITHDRAWN) {
            posts.skipTo(post.postId(), post.revision());
            return true;
        }
        UUID target = post.duplicateOf() == null ? null
                : posts.reportOf(post.duplicateOf().kind(), post.duplicateOf().id()).orElse(null);
        var evaluation = policy.evaluate(post, target != null && posts.isOpen(target, post.proposal().type()), Instant.now());
        // A new revision of something published is a warning, for example that a person reported the same case.
        boolean needsReview = switch (state) {
            case PENDING -> evaluation.action() == Action.REVIEW;
            case PUBLISHED, SOURCE_ADDED -> true;
            default -> false;
        };
        posts.save(post, evaluation, needsReview);
        // Three conditions: the owner allows it, an administrator turned it on, and Deduplication and Reports agree.
        if (state == State.PENDING && evaluation.action() != Action.REVIEW && evaluation.action() == post.recommendation()
                && autoPublishAllowed && posts.autoPublish()) {
            UUID report = evaluation.action() == Action.PUBLISH
                    ? publish(posts.find(post.postId()).orElseThrow(), Changes.NONE, SYSTEM) : addSource(post.postId(), post.sources(), target);
            posts.record(post.postId(), post.revision(), evaluation.action().name(), report, true, SYSTEM,
                    "Policy " + PublicationPolicy.VERSION);
        }
        return true;
    }

    @Transactional
    public ExternalPost decide(UUID postId, UUID actorId, DecisionRequest request) {
        posts.lock(postId);
        ExternalPost post = posts.find(postId).orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
        if (post.revision() != request.revision()) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "The post has a newer revision. Read it again.");
        }
        UUID report = post.reportId();
        switch (request.action()) {
            case PUBLISH -> {
                require(post, State.PENDING);
                report = publish(post, request.changes() == null ? Changes.NONE : request.changes(), actorId);
                if (request.reportId() != null) {
                    link(report, request.reportId());
                }
            }
            case ADD_SOURCE -> {
                require(post, State.PENDING);
                report = request.reportId() != null || post.duplicateOf() == null ? request.reportId()
                        : posts.reportOf(post.duplicateOf().kind(), post.duplicateOf().id()).orElse(null);
                ReportType type = request.changes() != null && request.changes().type() != null ? request.changes().type() : post.proposal().type();
                if (report == null || !posts.isOpen(report, type)) {
                    throw new ResponseStatusException(HttpStatus.CONFLICT, "The report must exist, be open and have the same type.");
                }
                addSource(postId, post.sources(), report);
            }
            case LINK -> {
                require(post, State.PUBLISHED);
                if (request.reportId() == null) {
                    throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "reportId is required.");
                }
                link(report, request.reportId());
                posts.finish(postId, post.state(), report);
            }
            case REJECT -> {
                require(post, State.PENDING);
                posts.finish(postId, State.REJECTED, null);
            }
            case WITHDRAW -> {
                require(post, State.PENDING, State.PUBLISHED, State.SOURCE_ADDED);
                // A report of a person stays: only the source of the post is removed from it.
                if (post.state() == State.PUBLISHED && posts.isPublished(report)) {
                    reports.close(report, actorId, ClosureReason.REMOVED, "External post withdrawn");
                }
                posts.withdraw(postId);
            }
            case KEEP -> {
                require(post, State.PUBLISHED, State.SOURCE_ADDED);
                posts.finish(postId, post.state(), report);
            }
        }
        posts.record(postId, post.revision(), request.action().name(), report, false, actorId, request.note().strip());
        return get(postId);
    }

    private UUID publish(ExternalPost post, Changes changes, UUID actorId) {
        Proposal found = post.proposal();
        boolean moved = changes.latitude() != null && changes.longitude() != null;
        if (!moved && (changes.latitude() != null || changes.longitude() != null)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Provide latitude and longitude together.");
        }
        Double latitude = moved ? changes.latitude() : found.latitude();
        var report = new CreateReportRequest(or(changes.type(), found.type()), or(changes.species(), found.species()),
                or(or(changes.sex(), found.sex()), Sex.UNKNOWN), or(or(changes.size(), found.size()), UNKNOWN),
                or(or(changes.ageRange(), found.ageRange()), UNKNOWN), null,
                changes.colors() != null ? changes.colors() : found.colors().isEmpty() ? List.of(UNKNOWN) : found.colors(),
                or(changes.description(), found.description()), latitude, moved ? changes.longitude() : found.longitude(),
                latitude == null ? null : ACCURACY_METERS, null, limited(or(changes.locality(), found.locality())), false);
        if (report.type() == null || report.species() == null || report.description() == null || report.description().isBlank()) {
            throw new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY, "Type, species and description are required.");
        }
        if (ContactData.in(report.description()) || ContactData.in(report.locality())) {
            throw new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY, "The text seems to have contact data. Correct it before publishing.");
        }
        UUID reportId = UUID.randomUUID();
        posts.markExternal(reportId, post.postId());
        reports.create(reportId, SYSTEM, report, List.of(), Instant.now().plus(expiration), actorId, "AI_SUGGESTION");
        posts.addSources(reportId, post.postId(), post.sources());
        for (var match : post.matches()) {
            if (match.result() == Result.RELATED) {
                posts.reportOf(match.kind(), match.id()).filter(other -> !other.equals(reportId))
                        .ifPresent(other -> posts.relate(reportId, other));
            }
        }
        posts.finish(post.postId(), State.PUBLISHED, reportId);
        return reportId;
    }

    private UUID addSource(UUID postId, List<Source> sources, UUID reportId) {
        posts.addSources(reportId, postId, sources);
        posts.finish(postId, State.SOURCE_ADDED, reportId);
        return reportId;
    }

    private void link(UUID reportId, UUID other) {
        if (reportId.equals(other) || reports.findPublisherId(other).isEmpty()) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "The related report must exist and be another one.");
        }
        posts.relate(reportId, other);
    }

    private static void require(ExternalPost post, State... allowed) {
        if (!List.of(allowed).contains(post.state())) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "The post is " + post.state() + " and does not accept this decision.");
        }
    }

    private static <T> T or(T first, T second) {
        return first != null ? first : second;
    }

    private static String limited(String place) {
        return place == null || place.length() <= 100 ? place : place.substring(0, 100);
    }

    @Transactional(readOnly = true)
    public ExternalPost get(UUID postId) {
        return posts.find(postId).orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND)).with(posts.decisions(postId));
    }

    public List<ExternalPost> list(Boolean needsReview, State state, int page, int size) {
        return posts.list(needsReview, state, page, size);
    }

    public record Settings(boolean autoPublish, boolean allowed) {
    }

    public Settings settings() {
        return new Settings(posts.autoPublish(), autoPublishAllowed);
    }

    public Settings autoPublish(boolean enabled, UUID actorId) {
        if (enabled && !autoPublishAllowed) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "Automatic publication is not approved in this environment.");
        }
        posts.autoPublish(enabled, Objects.requireNonNull(actorId));
        return settings();
    }

    public List<Map<String, Object>> evaluation() {
        return posts.evaluation();
    }

    /** Null for a report without external sources. */
    public ExternalInfo info(UUID reportId) {
        return posts.info(reportId);
    }
}
