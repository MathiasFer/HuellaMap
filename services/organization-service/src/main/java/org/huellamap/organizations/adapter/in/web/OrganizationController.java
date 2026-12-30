package org.huellamap.organizations.adapter.in.web;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.huellamap.organizations.adapter.in.web.Requests.AcceptRequest;
import org.huellamap.organizations.adapter.in.web.Requests.DecisionRequest;
import org.huellamap.organizations.adapter.in.web.Requests.ProfileRequest;
import org.huellamap.organizations.adapter.in.web.Requests.RoleRequest;
import org.huellamap.organizations.adapter.in.web.Responses.InvitationResponse;
import org.huellamap.organizations.adapter.in.web.Responses.OrganizationResponse;
import org.huellamap.organizations.application.OrganizationService;
import org.huellamap.organizations.domain.Organization.Member;
import org.huellamap.organizations.domain.OrganizationStatus;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.UUID;

@RestController
@RequestMapping("/api/organizations")
public class OrganizationController {
    private final OrganizationService organizations;

    public OrganizationController(OrganizationService organizations) {
        this.organizations = organizations;
    }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    OrganizationResponse apply(@Valid @RequestBody ProfileRequest request, Authentication caller) {
        return OrganizationResponse.of(organizations.apply(request.profile(), Callers.of(caller)));
    }

    @GetMapping("/mine")
    List<OrganizationResponse> mine(Authentication caller) {
        return organizations.mine(Callers.of(caller)).stream().map(OrganizationResponse::of).toList();
    }

    @GetMapping("/{id}")
    OrganizationResponse get(@PathVariable UUID id, Authentication caller) {
        return OrganizationResponse.of(organizations.get(id, Callers.of(caller)));
    }

    @PutMapping("/{id}")
    OrganizationResponse update(@PathVariable UUID id, @Valid @RequestBody ProfileRequest request, Authentication caller) {
        return OrganizationResponse.of(organizations.update(id, request.profile(), Callers.of(caller)));
    }

    @GetMapping("/{id}/members")
    List<Member> members(@PathVariable UUID id, Authentication caller) {
        return organizations.members(id, Callers.of(caller));
    }

    @PutMapping("/{id}/members/{accountId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void changeRole(@PathVariable UUID id, @PathVariable UUID accountId, @Valid @RequestBody RoleRequest request,
                    Authentication caller) {
        organizations.changeRole(id, accountId, request.role(), Callers.of(caller));
    }

    @DeleteMapping("/{id}/members/{accountId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void remove(@PathVariable UUID id, @PathVariable UUID accountId, Authentication caller) {
        organizations.remove(id, accountId, Callers.of(caller));
    }

    @PostMapping("/{id}/invitations")
    @ResponseStatus(HttpStatus.CREATED)
    InvitationResponse invite(@PathVariable UUID id, Authentication caller) {
        return new InvitationResponse(organizations.invite(id, Callers.of(caller)), 7);
    }

    @PostMapping("/invitations/accept")
    OrganizationResponse accept(@Valid @RequestBody AcceptRequest request, Authentication caller) {
        return OrganizationResponse.of(organizations.accept(request.code(), Callers.of(caller)));
    }

    // ---- Administrators (SecurityConfig requires the ADMIN role) -------------------------------

    @GetMapping("/admin")
    List<OrganizationResponse> list(@RequestParam(defaultValue = "PENDING") OrganizationStatus status,
                                    @RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page,
                                    @RequestParam(defaultValue = "20") @Min(1) @Max(100) int size) {
        return organizations.list(status, page, size).stream().map(OrganizationResponse::of).toList();
    }

    @PutMapping("/admin/{id}/status")
    OrganizationResponse decide(@PathVariable UUID id, @Valid @RequestBody DecisionRequest request, Authentication caller) {
        return OrganizationResponse.of(organizations.decide(id, request.status(), request.reason(), Callers.of(caller)));
    }
}
