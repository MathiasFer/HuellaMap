package org.huellamap.organizations.domain;

import java.time.Instant;
import java.util.UUID;

public record Organization(UUID id, String name, Kind kind, String locality, String website, String about,
                           OrganizationStatus status, String webhookUrl, int webhookSecretVersion, Instant createdAt) {

    public enum Kind {SHELTER, RESCUE_GROUP, VETERINARY, PUBLIC_ENTITY, OTHER}

    public enum Role {OWNER, MEMBER}

    public record Member(UUID accountId, Role role, Instant joinedAt) {
    }

    /** What the applicant or an owner can write. */
    public record Profile(String name, Kind kind, String locality, String website, String about) {
    }
}
