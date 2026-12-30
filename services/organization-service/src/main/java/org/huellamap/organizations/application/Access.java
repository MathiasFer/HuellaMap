package org.huellamap.organizations.application;

import org.huellamap.organizations.adapter.out.persistence.OrganizationStore;
import org.huellamap.organizations.domain.Caller;
import org.huellamap.organizations.domain.Organization;
import org.huellamap.organizations.domain.Organization.Role;
import org.huellamap.organizations.domain.OrganizationStatus;
import org.huellamap.organizations.domain.Refusal;
import org.huellamap.organizations.domain.Refusal.Code;

import java.util.UUID;

/**
 * Who can act for an organization. Keycloak gives the role; membership and approval are read here on every
 * request, so that neither of them can be deduced from the token. An administrator is not a member.
 */
public class Access {
    public static final String ORGANIZATION = "ORGANIZATION";
    public static final String ADMIN = "ADMIN";
    private final OrganizationStore organizations;

    public Access(OrganizationStore organizations) {
        this.organizations = organizations;
    }

    /** The same answer for an organization of others and for one that does not exist. */
    public Organization member(UUID organizationId, Caller caller) {
        if (organizations.role(organizationId, caller.accountId()).isEmpty()) {
            throw new Refusal(Code.NOT_A_MEMBER);
        }
        return organizations.find(organizationId).orElseThrow(() -> new Refusal(Code.NOT_A_MEMBER));
    }

    public Organization owner(UUID organizationId, Caller caller) {
        Organization organization = member(organizationId, caller);
        if (organizations.role(organizationId, caller.accountId()).filter(Role.OWNER::equals).isEmpty()) {
            throw new Refusal(Code.OWNER_REQUIRED);
        }
        return organization;
    }

    /** Operations of the organization: role, membership and approval, the three of them. */
    public Organization operator(UUID organizationId, Caller caller) {
        requireRole(caller);
        return approved(member(organizationId, caller));
    }

    public Organization operatingOwner(UUID organizationId, Caller caller) {
        requireRole(caller);
        return approved(owner(organizationId, caller));
    }

    /** For work that continues without a token: the account must still belong to an approved organization. */
    public boolean stillAllowed(UUID organizationId, UUID accountId) {
        return organizations.role(organizationId, accountId).isPresent()
                && organizations.find(organizationId).filter(o -> o.status() == OrganizationStatus.APPROVED).isPresent();
    }

    private static void requireRole(Caller caller) {
        if (!caller.has(ORGANIZATION)) {
            throw new Refusal(Code.ROLE_REQUIRED);
        }
    }

    private static Organization approved(Organization organization) {
        if (organization.status() != OrganizationStatus.APPROVED) {
            throw new Refusal(Code.ORGANIZATION_NOT_APPROVED);
        }
        return organization;
    }
}
