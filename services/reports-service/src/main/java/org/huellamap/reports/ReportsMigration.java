package org.huellamap.reports;

import java.util.Arrays;
import java.util.Set;
import java.util.TreeSet;
import java.util.stream.Collectors;

import org.flywaydb.core.Flyway;
import org.flywaydb.core.api.MigrationInfo;
import org.flywaydb.core.api.MigrationInfoService;

public final class ReportsMigration {
    private static final Set<String> MODES = Set.of("migrate", "check-rollback");

    private ReportsMigration() {
    }

    static boolean requested() {
        String mode = System.getenv("REPORTS_MIGRATE_MODE");
        return mode != null && !mode.isBlank();
    }

    static int run() {
        String mode = System.getenv("REPORTS_MIGRATE_MODE");
        if (!MODES.contains(mode)) {
            System.err.println("Unsupported REPORTS_MIGRATE_MODE: " + mode);
            return 2;
        }
        return run(mode, required("REPORTS_DB_URL"), required("REPORTS_DB_USER"), required("REPORTS_DB_PASSWORD"));
    }

    static int run(String mode, String url, String user, String password) {
        Flyway flyway = Flyway.configure()
            .dataSource(url, user, password)
            .locations("classpath:db/migration")
            .load();
        if ("migrate".equals(mode)) {
            Assessment before = assess(flyway.info());
            if (!before.ahead().isEmpty()) {
                System.out.println("REPORTS_SCHEMA_AHEAD=" + before.ahead());
                return 3;
            }
            flyway.migrate();
            MigrationInfo current = flyway.info().current();
            System.out.println("REPORTS_MIGRATION_COMPLETE=true");
            System.out.println("REPORTS_SCHEMA_VERSION=" + (current == null ? "" : current.getVersion()));
            return 0;
        }
        Assessment assessment = assess(flyway.info());
        System.out.println("REPORTS_APPLIED=" + assessment.applied());
        System.out.println("REPORTS_RESOLVED=" + assessment.resolved());
        System.out.println("REPORTS_SCHEMA_AHEAD=" + assessment.ahead());
        if (!assessment.ahead().isEmpty()) {
            return 3;
        }
        if (!assessment.pending().isEmpty()) {
            System.out.println("REPORTS_SCHEMA_PENDING=" + assessment.pending());
            return 2;
        }
        flyway.validate();
        System.out.println("REPORTS_SCHEMA_COMPATIBLE=true");
        return 0;
    }

    static Assessment assess(MigrationInfoService info) {
        Set<String> applied = versions(info.applied());
        Set<String> resolved = Arrays.stream(info.all())
            .filter(migration -> migration.getState().isResolved())
            .map(ReportsMigration::version)
            .filter(version -> version != null)
            .collect(Collectors.toCollection(TreeSet::new));
        Set<String> pending = versions(info.pending());
        Set<String> ahead = new TreeSet<>(applied);
        ahead.removeAll(resolved);
        return new Assessment(applied, resolved, pending, ahead);
    }

    private static Set<String> versions(MigrationInfo[] migrations) {
        return Arrays.stream(migrations)
            .map(ReportsMigration::version)
            .filter(version -> version != null)
            .collect(Collectors.toCollection(TreeSet::new));
    }

    private static String version(MigrationInfo migration) {
        return migration.getVersion() == null ? null : migration.getVersion().getVersion();
    }

    private static String required(String name) {
        String value = System.getenv(name);
        if (value == null || value.isBlank()) {
            throw new IllegalStateException(name + " is required");
        }
        return value;
    }

    record Assessment(Set<String> applied, Set<String> resolved, Set<String> pending, Set<String> ahead) {
    }
}
