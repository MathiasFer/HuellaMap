package org.huellamap.reports.external;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import org.huellamap.reports.external.ExternalPost.State;
import org.springframework.http.HttpStatus;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;
import java.util.Map;
import java.util.UUID;

@RestController
@RequestMapping("/api/reports/admin/external-posts")
@PreAuthorize("hasRole('ADMIN')")
public class ExternalPostController {
    private final ExternalPostService posts;

    public ExternalPostController(ExternalPostService posts) {
        this.posts = posts;
    }

    /** Without filters, only the cases that need a person. */
    @GetMapping
    public List<ExternalPost> list(@RequestParam(required = false) State state, @RequestParam(required = false) Boolean needsReview,
                                   @RequestParam(defaultValue = "0") int page, @RequestParam(defaultValue = "20") int size) {
        if (page < 0 || page > 1_000_000 || size < 1 || size > 50) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "page must be between 0 and 1000000 and size between 1 and 50.");
        }
        return posts.list(needsReview == null && state == null ? Boolean.TRUE : needsReview, state, page, size);
    }

    @GetMapping("/{postId}")
    public ExternalPost get(@PathVariable UUID postId) {
        return posts.get(postId);
    }

    @PostMapping("/{postId}/decisions")
    public ExternalPost decide(@PathVariable UUID postId, Authentication authentication, @Valid @RequestBody DecisionRequest request) {
        return posts.decide(postId, UUID.fromString(authentication.getName()), request);
    }

    @GetMapping("/settings")
    public ExternalPostService.Settings settings() {
        return posts.settings();
    }

    public record SettingsRequest(@NotNull Boolean autoPublish) {
    }

    @PutMapping("/settings")
    public ExternalPostService.Settings settings(Authentication authentication, @Valid @RequestBody SettingsRequest request) {
        return posts.autoPublish(request.autoPublish(), UUID.fromString(authentication.getName()));
    }

    @GetMapping("/evaluation")
    public List<Map<String, Object>> evaluation() {
        return posts.evaluation();
    }
}
