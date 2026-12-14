package org.huellamap.reports;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.util.Set;

import org.flywaydb.core.api.MigrationInfo;
import org.flywaydb.core.api.MigrationInfoService;
import org.flywaydb.core.api.MigrationState;
import org.flywaydb.core.api.MigrationVersion;
import org.junit.jupiter.api.Test;

class ReportsMigrationTest {
    @Test
    void reportsAnAppliedVersionMissingFromTheBaseline() {
        MigrationInfo v1 = migration("1", MigrationState.SUCCESS);
        MigrationInfo v2 = migration("2", MigrationState.PENDING);
        MigrationInfo v3 = migration("3", MigrationState.FUTURE_SUCCESS);
        MigrationInfoService info = mock(MigrationInfoService.class);
        when(info.all()).thenReturn(new MigrationInfo[] {v1, v2, v3});
        when(info.applied()).thenReturn(new MigrationInfo[] {v1, v3});
        when(info.pending()).thenReturn(new MigrationInfo[] {v2});

        ReportsMigration.Assessment assessment = ReportsMigration.assess(info);

        assertEquals(Set.of("3"), assessment.ahead());
        assertEquals(Set.of("2"), assessment.pending());
    }

    @Test
    void acceptsAnAppliedSchemaResolvedByTheBaseline() {
        MigrationInfo v1 = migration("1", MigrationState.SUCCESS);
        MigrationInfo v2 = migration("2", MigrationState.SUCCESS);
        MigrationInfoService info = mock(MigrationInfoService.class);
        when(info.all()).thenReturn(new MigrationInfo[] {v1, v2});
        when(info.applied()).thenReturn(new MigrationInfo[] {v1, v2});
        when(info.pending()).thenReturn(new MigrationInfo[] {});

        ReportsMigration.Assessment assessment = ReportsMigration.assess(info);

        assertEquals(Set.of(), assessment.ahead());
        assertEquals(Set.of(), assessment.pending());
    }

    private static MigrationInfo migration(String version, MigrationState state) {
        MigrationInfo info = mock(MigrationInfo.class);
        when(info.getVersion()).thenReturn(MigrationVersion.fromVersion(version));
        when(info.getState()).thenReturn(state);
        return info;
    }
}
