package org.huellamap.organizations.adapter.out.persistence;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

import java.time.Duration;
import java.util.List;
import java.util.UUID;

/** Pending work. "delivery" identifies one attempt: whoever has an old number cannot change anything. */
@Repository
public class WorkStore {
    public enum Kind {BATCH, EXPORT, WEBHOOK}

    public record Item(Kind kind, UUID organizationId, UUID targetId, int delivery, int failures) {
    }

    private static final String MINE = " WHERE kind = ? AND organization_id = ? AND target_id = ? AND delivery = ?";
    private final JdbcClient jdbc;

    public WorkStore(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public void add(Kind kind, UUID organization, UUID target) {
        jdbc.sql("INSERT INTO work_item (kind, organization_id, target_id) VALUES (?, ?, ?) ON CONFLICT DO NOTHING")
                .params(kind.name(), organization, target).update();
    }

    public List<Item> claim(Kind kind, Duration lease, int limit) {
        return jdbc.sql("""
                UPDATE work_item w SET delivery = w.delivery + 1, due_at = now() + make_interval(secs => ?)
                FROM (SELECT kind, organization_id, target_id FROM work_item WHERE kind = ? AND due_at <= now()
                      ORDER BY due_at LIMIT ? FOR UPDATE SKIP LOCKED) due
                WHERE w.kind = due.kind AND w.organization_id = due.organization_id AND w.target_id = due.target_id
                RETURNING w.organization_id, w.target_id, w.delivery, w.failures
                """).params(lease.toSeconds(), kind.name(), limit).query((row, number) -> new Item(kind,
                row.getObject("organization_id", UUID.class), row.getObject("target_id", UUID.class),
                row.getInt("delivery"), row.getInt("failures"))).list();
    }

    /** Confirms that the attempt is still the current one and gives it more time. */
    public boolean extend(Item item, Duration lease) {
        return jdbc.sql("UPDATE work_item SET due_at = now() + make_interval(secs => ?)" + MINE)
                .params(lease.toSeconds(), item.kind().name(), item.organizationId(), item.targetId(), item.delivery())
                .update() == 1;
    }

    /** Returns the failures so far, or 0 if the attempt is no longer the current one. */
    public int failed(Item item, Duration firstRetry) {
        return jdbc.sql("UPDATE work_item SET failures = failures + 1, "
                        + "due_at = now() + make_interval(secs => ? * power(2, least(failures, 8)))" + MINE + " RETURNING failures")
                .params(firstRetry.toMillis() / 1000.0, item.kind().name(), item.organizationId(), item.targetId(), item.delivery())
                .query(Integer.class).optional().orElse(0);
    }

    /** Sends it again soon without counting a failure: the broker was not available. */
    public void postpone(Item item, Duration wait) {
        extend(item, wait);
    }

    /** True for the attempt that finishes the work. */
    public boolean finish(Item item) {
        return jdbc.sql("DELETE FROM work_item" + MINE)
                .params(item.kind().name(), item.organizationId(), item.targetId(), item.delivery()).update() == 1;
    }
}
