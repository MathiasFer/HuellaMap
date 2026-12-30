package org.huellamap.organizations.application;

import org.huellamap.organizations.adapter.out.persistence.OrganizationStore;
import org.huellamap.organizations.domain.Caller;
import org.huellamap.organizations.domain.Organization;
import org.huellamap.organizations.domain.Organization.Member;
import org.huellamap.organizations.domain.Organization.Profile;
import org.huellamap.organizations.domain.Organization.Role;
import org.huellamap.organizations.domain.OrganizationStatus;
import org.huellamap.organizations.domain.Refusal;
import org.huellamap.organizations.domain.Refusal.Code;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.transaction.annotation.Transactional;

import java.security.SecureRandom;
import java.time.Duration;
import java.util.Base64;
import java.util.List;
import java.util.UUID;

/** Profiles, approval and membership. Keycloak keeps accounts and roles, and nothing here changes them. */
@Transactional
public class OrganizationService {
    static final Duration INVITATION_LIFETIME = Duration.ofDays(7);
    private static final int MAX_INVITATIONS = 20;
    private final SecureRandom random = new SecureRandom();
    private final OrganizationStore store;
    private final Access access;

    public OrganizationService(OrganizationStore store, Access access) {
        this.store = store;
        this.access = access;
    }

    /** Any account can apply. The application gives no permission until an administrator approves it. */
    public Organization apply(Profile profile, Caller caller) {
        store.lockAccount(caller.accountId());
        if (store.hasPendingApplication(caller.accountId())) {
            throw new Refusal(Code.APPLICATION_PENDING);
        }
        UUID id = UUID.randomUUID();
        try {
            store.insert(id, profile);
        } catch (DuplicateKeyException exception) {
            throw new Refusal(Code.NAME_TAKEN);
        }
        store.addMember(id, caller.accountId(), Role.OWNER);
        return store.find(id).orElseThrow();
    }

    public Organization update(UUID id, Profile profile, Caller caller) {
        Organization current = access.owner(id, caller);
        store.lock(id);
        current = store.find(id).orElse(current);
        // What the administrator approved cannot change afterwards.
        boolean identityChanged = !current.name().equals(profile.name()) || current.kind() != profile.kind();
        if (identityChanged && current.status() != OrganizationStatus.PENDING) {
            throw new Refusal(Code.NAME_LOCKED);
        }
        try {
            store.update(id, profile);
        } catch (DuplicateKeyException exception) {
            throw new Refusal(Code.NAME_TAKEN);
        }
        return store.find(id).orElseThrow();
    }

    @Transactional(readOnly = true)
    public List<Organization> mine(Caller caller) {
        return store.ofAccount(caller.accountId());
    }

    @Transactional(readOnly = true)
    public Organization get(UUID id, Caller caller) {
        if (caller.has(Access.ADMIN)) {
            return store.find(id).orElseThrow(() -> new Refusal(Code.NOT_FOUND));
        }
        return access.member(id, caller);
    }

    @Transactional(readOnly = true)
    public List<Organization> list(OrganizationStatus status, int page, int size) {
        return store.list(status, page, size);
    }

    /** Only for administrators; the web adapter checks the role. */
    public Organization decide(UUID id, OrganizationStatus next, String reason, Caller administrator) {
        store.lock(id);
        Organization current = store.find(id).orElseThrow(() -> new Refusal(Code.NOT_FOUND));
        if (!current.status().canBecome(next)) {
            throw new Refusal(Code.DECISION_NOT_ALLOWED);
        }
        store.decide(id, current.status(), next, administrator.accountId(), reason);
        return store.find(id).orElseThrow();
    }

    // ---- Members -----------------------------------------------------------------------------

    @Transactional(readOnly = true)
    public List<Member> members(UUID id, Caller caller) {
        get(id, caller);
        return store.members(id);
    }

    /** The code is returned once and only its hash is kept. Joining needs the consent of the other account. */
    public String invite(UUID id, Caller caller) {
        access.operatingOwner(id, caller);
        store.lock(id);
        if (store.openInvitations(id) >= MAX_INVITATIONS) {
            throw new Refusal(Code.TOO_MANY_INVITATIONS);
        }
        byte[] bytes = new byte[24];
        random.nextBytes(bytes);
        String code = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        store.addInvitation(id, Hashes.sha256(code), caller.accountId(), INVITATION_LIFETIME);
        return code;
    }

    public Organization accept(String code, Caller caller) {
        UUID id = store.acceptInvitation(Hashes.sha256(code), caller.accountId())
                .orElseThrow(() -> new Refusal(Code.INVITATION_INVALID));
        store.addMember(id, caller.accountId(), Role.MEMBER);
        return store.find(id).orElseThrow();
    }

    public void changeRole(UUID id, UUID accountId, Role role, Caller caller) {
        access.operatingOwner(id, caller);
        store.lock(id);
        Role current = store.role(id, accountId).orElseThrow(() -> new Refusal(Code.NOT_FOUND));
        if (current == Role.OWNER && role != Role.OWNER) {
            requireAnotherOwner(id);
        }
        store.setRole(id, accountId, role);
    }

    /** An owner removes a member, or a member leaves. */
    public void remove(UUID id, UUID accountId, Caller caller) {
        if (accountId.equals(caller.accountId())) {
            access.member(id, caller);
        } else {
            access.owner(id, caller);
        }
        store.lock(id);
        Role current = store.role(id, accountId).orElseThrow(() -> new Refusal(Code.NOT_FOUND));
        if (current == Role.OWNER) {
            requireAnotherOwner(id);
        }
        store.removeMember(id, accountId);
    }

    private void requireAnotherOwner(UUID id) {
        if (store.members(id).stream().filter(member -> member.role() == Role.OWNER).count() < 2) {
            throw new Refusal(Code.LAST_OWNER);
        }
    }
}
