# HM-52 — PostgreSQL defense in depth

## Search pilot

Search is the first service with separated roles. The pilot is disabled by default and restricted to QA. Its security groups and the RDS subnet group continue to use private RDS with source security group rules on TCP 5432. The parameter group requires TLS and SCRAM. Neither the default application configuration nor the protected delivery workflows opt into the pilot.

| Role | Purpose | Credential |
| --- | --- | --- |
| `search` | NOLOGIN owner. Existing objects and both old and new dump formats retain the same owner. | None used by applications |
| `search_migrator` | Dedicated migration login. Sessions in `search` assume the owner role. | QA SecureString `search/migrator-password`, limited to bootstrap and the approved migration runner |
| `search_runtime` | Service login. DML only on the seven projection tables and usage on their generated sequences. | QA SecureString `search/db-password` |

Each login can connect only to its service database. The Search runtime has no schema creation, temporary tables, owner membership or Flyway history privileges. Default ACLs grant no access to future tables and sequences to the runtime. Review new schema changes and update the explicit grants before starting a candidate that needs new objects.

## Activation order for an approved QA rehearsal

1. Preserve a verified recovery point, stop Search writers and consumers, and keep Search task count at zero and exposure disabled. Verify that the migration runner and bootstrap can use the QA-scoped references. Supply the migrator password through the approved secret store. Do not put values into Terraform inputs.
2. Set `database_bootstrap.search_role_isolation = true` and configure Search with `database_user = "search_runtime"`, `external_migrations = true` and its existing runtime password reference. Apply only the reviewed plan through protected delivery. Execute the existing one-off bootstrap against the isolated database to create and check the roles. Keep `verify-full` with the verified RDS CA.
3. Run Flyway `validate` and the approved versioned migrations as `search_migrator` from a private migration runner using the migration files for the selected Search digest. Use the existing history table in `public`; do not baseline, repair or rewrite it to force acceptance. The Search runtime task receives no migration secret and starts with Flyway disabled.
4. Re-run bootstrap to apply the runtime ACLs, then verify Flyway history, required table/sequence access, runtime readiness and negative tests before enabling Search. Fresh logical restore and snapshot recovery must reach this checkpoint before starting Search.
5. Rollback in maintenance: stop Search, revoke the migrator's owner membership, reset its default role in `search`, disable the split logins and restore LOGIN on `search` with its approved legacy credential. Restore the reviewed pre-pilot task configuration. Decide rollback of schema changes separately. Reuse the verified restore point if data changed incompatibly.

The existing automated `clean_account.py up` path remains on the default roles. The opt-in pilot uses the explicit bootstrap and migration sequence above. Wire a durable, release-authenticated migration checkpoint into automated ephemeral reconstruction before enabling the pilot for routine QA operation.

## Evidence and follow-up

Local PostgreSQL tests cover legacy and split dump restoration, owner and runtime denial, verified TLS and cross-service login denials. Mocked Terraform checks cover private encrypted RDS, security group references and refusal to enable split roles in PROD. A local network namespace and mocked plans cannot establish live public reachability. Keep Search on the existing runtime model until locked QA plan review, scoped external reachability verification and an approved isolated rehearsal succeed.

Administrative auditing is a separate stretch gate. Use connection and narrowly scoped administrative events, gated log-reader access and a seven-day retention cap. Avoid statement bodies and bind values. Validate redaction with synthetic values before enabling export. Audit export and credential rotation require their own operational approval.
