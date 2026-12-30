package org.huellamap.organizations.adapter.out.persistence;

import org.huellamap.organizations.domain.Organization;
import org.huellamap.organizations.domain.Organization.Kind;
import org.huellamap.organizations.domain.Organization.Member;
import org.huellamap.organizations.domain.Organization.Profile;
import org.huellamap.organizations.domain.Organization.Role;
import org.huellamap.organizations.domain.OrganizationStatus;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

import java.time.Duration;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

@Repository
public class OrganizationStore {
    private static final String SELECT = "SELECT o.* FROM organization o ";
    private static final RowMapper<Organization> ORGANIZATION = (row, number) -> new Organization(
            row.getObject("id", UUID.class), row.getString("name"), Kind.valueOf(row.getString("kind")),
            row.getString("locality"), row.getString("website"), row.getString("about"),
            OrganizationStatus.valueOf(row.getString("status")), row.getString("webhook_url"),
            row.getInt("webhook_secret_version"), row.getTimestamp("created_at").toInstant());
    private final JdbcClient jdbc;

    public OrganizationStore(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public Optional<Organization> find(UUID id) {
        return jdbc.sql(SELECT + "WHERE id = ?").param(id).query(ORGANIZATION).optional();
    }

    public List<Organization> ofAccount(UUID account) {
        return jdbc.sql(SELECT + "JOIN membership m ON m.organization_id = o.id WHERE m.account_id = ? ORDER BY o.created_at")
                .param(account).query(ORGANIZATION).list();
    }

    public List<Organization> list(OrganizationStatus status, int page, int size) {
        return jdbc.sql(SELECT + "WHERE status = ? ORDER BY created_at, id LIMIT ? OFFSET ?")
                .params(status.name(), size, (long) page * size).query(ORGANIZATION).list();
    }

    /** Serializes the changes that depend on the members, the status or the quota of one organization. */
    public void lock(UUID id) {
        jdbc.sql("SELECT id FROM organization WHERE id = ? FOR UPDATE").param(id).query(UUID.class).optional();
    }

    public void lockAccount(UUID account) {
        jdbc.sql("SELECT pg_advisory_xact_lock(hashtextextended(?, 71))::text").param(account.toString())
                .query(String.class).optional();
    }

    public boolean hasPendingApplication(UUID account) {
        return jdbc.sql("""
                SELECT EXISTS (SELECT 1 FROM organization o JOIN membership m ON m.organization_id = o.id
                               WHERE m.account_id = ? AND m.role = 'OWNER' AND o.status = 'PENDING')
                """).param(account).query(Boolean.class).single();
    }

    public void insert(UUID id, Profile profile) {
        jdbc.sql("INSERT INTO organization (id, name, kind, locality, website, about) VALUES (?, ?, ?, ?, ?, ?)")
                .params(java.util.Arrays.asList(id, profile.name(), profile.kind().name(), profile.locality(),
                        profile.website(), profile.about())).update();
    }

    public void update(UUID id, Profile profile) {
        jdbc.sql("""
                UPDATE organization SET name = ?, kind = ?, locality = ?, website = ?, about = ?, updated_at = now()
                WHERE id = ?
                """).params(java.util.Arrays.asList(profile.name(), profile.kind().name(), profile.locality(),
                profile.website(), profile.about(), id)).update();
    }

    public void decide(UUID id, OrganizationStatus from, OrganizationStatus to, UUID actor, String reason) {
        jdbc.sql("UPDATE organization SET status = ?, updated_at = now() WHERE id = ?").params(to.name(), id).update();
        jdbc.sql("""
                INSERT INTO organization_decision (organization_id, old_status, new_status, actor_id, reason)
                VALUES (?, ?, ?, ?, ?)
                """).params(java.util.Arrays.asList(id, from.name(), to.name(), actor, reason)).update();
    }

    /** Sets or removes the address. Every new address gets a new secret. */
    public int setWebhook(UUID id, String url) {
        return jdbc.sql("""
                UPDATE organization SET webhook_url = ?, webhook_secret_version = webhook_secret_version + 1,
                       updated_at = now() WHERE id = ? RETURNING webhook_secret_version
                """).params(java.util.Arrays.asList(url, id)).query(Integer.class).single();
    }

    // ---- Members -----------------------------------------------------------------------------

    public Optional<Role> role(UUID organization, UUID account) {
        return jdbc.sql("SELECT role FROM membership WHERE organization_id = ? AND account_id = ?")
                .params(organization, account).query(String.class).optional().map(Role::valueOf);
    }

    public List<Member> members(UUID organization) {
        return jdbc.sql("SELECT * FROM membership WHERE organization_id = ? ORDER BY joined_at, account_id")
                .param(organization).query((row, number) -> new Member(row.getObject("account_id", UUID.class),
                        Role.valueOf(row.getString("role")), row.getTimestamp("joined_at").toInstant())).list();
    }

    /** An account that already belongs keeps its role. */
    public void addMember(UUID organization, UUID account, Role role) {
        jdbc.sql("INSERT INTO membership (organization_id, account_id, role) VALUES (?, ?, ?) ON CONFLICT DO NOTHING")
                .params(organization, account, role.name()).update();
    }

    public void setRole(UUID organization, UUID account, Role role) {
        jdbc.sql("UPDATE membership SET role = ? WHERE organization_id = ? AND account_id = ?")
                .params(role.name(), organization, account).update();
    }

    public void removeMember(UUID organization, UUID account) {
        jdbc.sql("DELETE FROM membership WHERE organization_id = ? AND account_id = ?").params(organization, account).update();
        // Otherwise the removed account could return with a code that it created before.
        jdbc.sql("DELETE FROM invitation WHERE organization_id = ? AND created_by = ? AND accepted_at IS NULL")
                .params(organization, account).update();
    }

    public int openInvitations(UUID organization) {
        return jdbc.sql("SELECT count(*) FROM invitation WHERE organization_id = ? AND accepted_at IS NULL AND expires_at > now()")
                .param(organization).query(Integer.class).single();
    }

    public void addInvitation(UUID organization, String codeHash, UUID creator, Duration lifetime) {
        jdbc.sql("""
                INSERT INTO invitation (organization_id, code_hash, created_by, expires_at)
                VALUES (?, ?, ?, now() + make_interval(secs => ?))
                """).params(organization, codeHash, creator, lifetime.toSeconds()).update();
    }

    /** Uses the code, if it is still open and the organization is approved. */
    public Optional<UUID> acceptInvitation(String codeHash, UUID account) {
        return jdbc.sql("""
                UPDATE invitation i SET accepted_by = ?, accepted_at = now() FROM organization o
                WHERE i.code_hash = ? AND i.accepted_at IS NULL AND i.expires_at > now()
                  AND o.id = i.organization_id AND o.status = 'APPROVED'
                RETURNING i.organization_id
                """).params(account, codeHash).query(UUID.class).optional();
    }
}
