package org.huellamap.search.adapter.out.persistence;

import org.huellamap.search.application.ProjectionTarget;
import org.huellamap.search.application.SourcePosition.SourcePartition;
import org.huellamap.search.application.port.out.GenerationRegistry;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Consumer;
import java.util.function.Supplier;

/** Generation registry in PostgreSQL; see {@link GenerationRegistry} for the locking protocol. */
public class JdbcGenerationRegistry implements GenerationRegistry {
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;

    public JdbcGenerationRegistry(JdbcTemplate jdbc, PlatformTransactionManager transactions) {
        this.jdbc = jdbc;
        this.transactions = new TransactionTemplate(transactions);
    }

    @Override
    public List<ProjectionTarget> lockWriteTargets() {
        jdbc.queryForObject("SELECT id FROM generation_lock WHERE id = 1 FOR SHARE", Integer.class);
        return jdbc.query("SELECT name FROM index_generation WHERE status IN ('ACTIVE', 'BUILDING')",
                (rs, row) -> new ProjectionTarget(rs.getString("name")));
    }

    @Override
    public Optional<ProjectionTarget> active() {
        return jdbc.query("SELECT name FROM index_generation WHERE status = 'ACTIVE'",
                (rs, row) -> new ProjectionTarget(rs.getString("name"))).stream().findFirst();
    }

    @Override
    public Optional<Generation> find(ProjectionTarget target) {
        List<Status> status = jdbc.query("SELECT status FROM index_generation WHERE name = ?",
                (rs, row) -> Status.valueOf(rs.getString("status")), target.indexName());
        if (status.isEmpty()) {
            return Optional.empty();
        }
        Map<SourcePartition, Long> barrier = new HashMap<>();
        jdbc.query("SELECT topic, partition_no, next_offset FROM generation_barrier WHERE generation = ?",
                rs -> {
                    barrier.put(new SourcePartition(rs.getString("topic"), rs.getInt("partition_no")),
                            rs.getLong("next_offset"));
                }, target.indexName());
        return Optional.of(new Generation(target, status.get(0), barrier));
    }

    @Override
    public void bootstrap(ProjectionTarget target) {
        transactions.executeWithoutResult(status -> {
            lockExclusively();
            if (active().isEmpty()) {
                jdbc.update("""
                        INSERT INTO index_generation (name, status) VALUES (?, 'ACTIVE')
                        ON CONFLICT (name) DO UPDATE SET status = 'ACTIVE', changed_at = now()
                        """, target.indexName());
            }
        });
    }

    @Override
    public Generation register(ProjectionTarget target, Supplier<Map<SourcePartition, Long>> logEnd) {
        return transactions.execute(status -> {
            lockExclusively();
            Optional<Generation> existing = find(target);
            if (existing.isPresent()) {
                return existing.get();
            }
            // Read under the exclusive lock: no live event is being handled right now, and every
            // event at or after these offsets will be handled after this transaction commits.
            Map<SourcePartition, Long> barrier = logEnd.get();
            jdbc.update("INSERT INTO index_generation (name, status) VALUES (?, 'BUILDING')", target.indexName());
            barrier.forEach((partition, offset) -> jdbc.update("""
                    INSERT INTO generation_barrier (generation, topic, partition_no, next_offset) VALUES (?, ?, ?, ?)
                    """, target.indexName(), partition.topic(), partition.partition(), offset));
            return new Generation(target, Status.BUILDING, barrier);
        });
    }

    @Override
    public void promote(ProjectionTarget target, Runnable switchReads) {
        transactions.executeWithoutResult(status -> {
            lockExclusively();
            String current = jdbc.queryForObject("SELECT status FROM index_generation WHERE name = ?",
                    String.class, target.indexName());
            if (!Status.BUILDING.name().equals(current)) {
                throw new IllegalStateException("Only a BUILDING generation can be promoted; it is " + current + ".");
            }
            switchReads.run();
            jdbc.update("UPDATE index_generation SET status = 'RETIRED', changed_at = now() WHERE status = 'ACTIVE'");
            jdbc.update("UPDATE index_generation SET status = 'ACTIVE', changed_at = now() WHERE name = ?",
                    target.indexName());
        });
    }

    @Override
    public void abandon(ProjectionTarget target, Consumer<ProjectionTarget> restoreReads) {
        transactions.executeWithoutResult(status -> {
            lockExclusively();
            restoreReads.accept(active().orElseThrow());
            int changed = jdbc.update("""
                    UPDATE index_generation SET status = 'ABANDONED', changed_at = now()
                     WHERE name = ? AND status = 'BUILDING'
                    """, target.indexName());
            if (changed == 0) {
                throw new IllegalStateException("Only a BUILDING generation can be abandoned.");
            }
        });
    }

    @Override
    public ProjectionTarget reconcileReads(Consumer<ProjectionTarget> switchReads) {
        return transactions.execute(status -> {
            lockExclusively();
            ProjectionTarget target = active().orElseThrow();
            switchReads.accept(target);
            return target;
        });
    }

    private void lockExclusively() {
        jdbc.queryForObject("SELECT id FROM generation_lock WHERE id = 1 FOR UPDATE", Integer.class);
    }
}
