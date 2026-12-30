package org.huellamap.organizations.adapter.in.web;

import org.huellamap.organizations.domain.Caller;
import org.springframework.security.core.Authentication;

import java.util.UUID;
import java.util.stream.Collectors;

/** The account comes from the verified token and never from the request. */
final class Callers {
    private Callers() {
    }

    static Caller of(Authentication authentication) {
        return new Caller(UUID.fromString(authentication.getName()), authentication.getAuthorities().stream()
                .map(authority -> authority.getAuthority().replaceFirst("^ROLE_", "")).collect(Collectors.toUnmodifiableSet()));
    }
}
