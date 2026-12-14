package org.huellamap.reports;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.sql.DriverManager;
import java.sql.SQLException;

import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.utility.DockerImageName;

/** Runs the real migration task paths against PostgreSQL. The exit codes decide whether a release continues. */
@Testcontainers
class ReportsMigrationIntegrationTest {
    private static final int COMPLETE = 0;
    private static final int PENDING = 2;
    private static final int AHEAD = 3;

    // Not static: every test starts from an empty database that already has PostGIS.
    @Container
    private final PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>(
        DockerImageName.parse("postgis/postgis:16-3.4").asCompatibleSubstituteFor("postgres"));

    private int bundled;

    @BeforeEach
    void countBundledMigrations() {
        bundled = Flyway.configure()
            .dataSource(postgres.getJdbcUrl(), postgres.getUsername(), postgres.getPassword())
            .load().info().all().length;
    }

    @Test
    void emptySchemaIsMigratedButIsNotReadyForARollback() throws SQLException {
        assertEquals(PENDING, run("check-rollback"));
        assertEquals(COMPLETE, run("migrate"));
        assertEquals(bundled, appliedMigrations());
    }

    @Test
    void compatibleSchemaIsAcceptedWithoutChanges() throws SQLException {
        run("migrate");

        assertEquals(COMPLETE, run("migrate"));
        assertEquals(COMPLETE, run("check-rollback"));
        assertEquals(bundled, appliedMigrations());
    }

    @Test
    void advancedSchemaIsRejectedWithoutChanges() throws SQLException {
        run("migrate");
        execute("""
            INSERT INTO flyway_schema_history
                (installed_rank, version, description, type, script, checksum, installed_by, execution_time, success)
            VALUES (1000, '9999', 'later release', 'SQL', 'V9999__later_release.sql', 1, 'test', 1, true)
            """);

        assertEquals(AHEAD, run("migrate"));
        assertEquals(AHEAD, run("check-rollback"));
        assertEquals(bundled + 1, appliedMigrations());
    }

    private int run(String mode) {
        return ReportsMigration.run(mode, postgres.getJdbcUrl(), postgres.getUsername(), postgres.getPassword());
    }

    private int appliedMigrations() throws SQLException {
        try (var connection = DriverManager.getConnection(
                 postgres.getJdbcUrl(), postgres.getUsername(), postgres.getPassword());
             var result = connection.createStatement().executeQuery(
                 "SELECT count(*) FROM flyway_schema_history WHERE success AND version IS NOT NULL")) {
            result.next();
            return result.getInt(1);
        }
    }

    private void execute(String sql) throws SQLException {
        try (var connection = DriverManager.getConnection(
                 postgres.getJdbcUrl(), postgres.getUsername(), postgres.getPassword());
             var statement = connection.createStatement()) {
            statement.execute(sql);
        }
    }
}
