package org.huellamap.organizations.domain;

import java.util.Set;
import java.util.UUID;

/** Who is asking, as Keycloak says: the subject of the token and its realm roles. */
public record Caller(UUID accountId, Set<String> roles) {
    public boolean has(String role) {
        return roles.contains(role);
    }
}
