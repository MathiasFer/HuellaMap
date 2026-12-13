# HM-36 QA RDS cutover gate

QA account is 485209667102 in us-east-1. Keep the public application on the
existing EC2 deployment and both ECS pilots at zero. The authoritative
PostgreSQL instance remains the EC2 data host until a reviewed cutover.

## Evidence to review

Use the active EC2 application digests against the isolated rehearsal databases.
The temporary containers bind only on host loopback and are removed on exit.
The private Identity test compares the canonical discovery and JWKS against
the existing public HTTPS origin. The Reports database session is read-only,
Flyway is off, the Kafka target is loopback, and n8n, Groq and geocoding are off.
The active ASG application continues to use the original PostgreSQL source.

Before approval, use authorized QA test accounts and an authenticated private
operator transport to verify login, PKCE, refresh, logout, and Reports owner
and non-owner access against the restored data. Treat rehearsal tokens like
real QA tokens because the restored issuer and keys match QA. Do not send
those tokens to the live Reports endpoint or log them.

## Before taking the write freeze

1. Confirm a fresh encrypted automated backup and a recoverable RDS snapshot.
   Record the active digest, the base Compose manifest, target subnet and SG,
   application schema/migration history, and the source backup key identifier.
2. Approve and install a durable, service-specific RDS activation mechanism
   for both host bootstrap and future releases. Keep it inactive until cutover.
   The contract is one SSM String parameter per service at
   `/huellamap/qa/rds/activation/<service>`, schema 1, containing the reviewed
   Compose override, the purpose (`pilot` or `cutover`), the database, the
   service SecureString path, and the pinned us-east-1 CA URL and SHA-256.
   Absence means inactive. An unreadable or malformed marker makes the release
   fail closed instead of falling back to the previous database. Publish and
   remove it only with `scripts/activate-rds-ec2-runtime.py` after staging the
   service override; the publisher restarts nothing. `scripts/deploy-services.sh`
   resolves the marker on every release and replacement-host boot, then exports
   `HM36_RDS_IDENTITY_SERVICE_DB_PASSWORD`/`HM36_RDS_IDENTITY_SERVICE_CA_FILE`
   or `HM36_RDS_REPORTS_SERVICE_DB_PASSWORD`/`HM36_RDS_REPORTS_SERVICE_CA_FILE`
   for Compose. Test recovery on a replacement host and ensure the release
   workflow cannot reapply the old DB configuration after activation. Lock out
   routine releases and take the existing /opt/huellamap/app/.deploy.lock via
   flock for application Compose mutations, and coordinate ASG replacement
   handling during maintenance.
3. On an authorized VPC operator host, create the empty destination databases
   explicitly:

   ~~~sh
   python3 provision-rds-databases.py --purpose cutover --confirm-cutover-target
   ~~~

   The resulting SecureString paths are
   /huellamap/qa/rds/cutover/keycloak/DB_PASSWORD and
   /huellamap/qa/rds/cutover/reports/DB_PASSWORD. Prepare an override for each
   service with stage-rds-ec2-runtime.py --purpose cutover --service SERVICE
   --output-dir /etc/huellamap/rds-runtime. The stage command writes
   cutover-SERVICE.json and cutover-SERVICE.pem and does not restart a service.
   The override uses the service-specific placeholders
   HM36_RDS_IDENTITY_SERVICE_DB_PASSWORD/HM36_RDS_IDENTITY_SERVICE_CA_FILE or
   HM36_RDS_REPORTS_SERVICE_DB_PASSWORD/HM36_RDS_REPORTS_SERVICE_CA_FILE.
   Validate the staged Compose with config --quiet and a dummy value for that
   service's two variables. Never print the resolved Compose configuration.
   Publish the reviewed marker with
   activate-rds-ec2-runtime.py --action activate --service SERVICE --purpose
   cutover --runtime-dir /etc/huellamap/rds-runtime --confirm-activate only
   after operational approval; check it with --action status and remove it
   with --action deactivate --confirm-deactivate on rollback.
4. In the QA AWS profile, create the pre-cutover snapshot and wait for it
   outside the maintenance window. Use a unique recorded identifier.

   ~~~powershell
   aws sts get-caller-identity --profile huellamap-qa --region us-east-1 --query Account --output text
   aws rds create-db-snapshot --profile huellamap-qa --region us-east-1 --db-instance-identifier huellamap-qa-postgres --db-snapshot-identifier $snapshotId
   aws rds wait db-snapshot-available --profile huellamap-qa --region us-east-1 --db-snapshot-identifier $snapshotId
   ~~~

## After separate operational approval only

Run the steps for one service at a time. Identity uses keycloak and
identity-service. Reports uses reports and reports-service. Freeze external
writes to that service and drain work. Pause coordinated workers first for
Reports. Record in-flight outbox events and consumer offsets, and explicitly
keep Flyway, outbox, Kafka consumers and n8n suspended through initial checks.

On the application EC2 host, confirm the target is the healthy QA instance.
Use the existing release project and stop only the selected service.

~~~sh
compose=(docker compose --project-name huellamap-qa-app --project-directory /opt/huellamap/app -f /opt/huellamap/app/compose.yaml)
"${compose[@]}" stop "$service"
~~~

On the existing QA data host, set NOLOGIN for the selected source application
role and confirm no application sessions remain. Do not terminate sessions
blindly. Review and drain any outstanding connection first.

~~~sh
case "$db" in keycloak|reports) ;; *) exit 1 ;; esac
docker exec -i huellamap-qa-postgres sh -ec 'exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres' <<SQL
ALTER ROLE $db NOLOGIN;
SELECT count(*) FROM pg_stat_activity WHERE datname = '$db' AND backend_type = 'client backend';
SQL
~~~

After confirming zero, retain a recoverable encrypted source backup on
approved restricted storage. Set the approved encryption recipient and a
unique backup filename before running these commands. Verify the archive can
be read without writing plaintext to disk.

~~~sh
set -euo pipefail
umask 077
docker exec huellamap-qa-postgres sh -ec 'exec pg_dump -U "$POSTGRES_USER" -d "$1" -Fc --no-owner --no-acl' sh "$db" |
    gpg --batch --encrypt --recipient "$backup_recipient" --output "$backup_file"
gpg --decrypt "$backup_file" | docker exec -i huellamap-qa-postgres pg_restore --list >/dev/null
~~~

Use only the reviewed temporary data-host ingress/egress pair described in
ADR 0010. Stage both Python files on the data host, run the guarded logical
restore, and remove the temporary network rules even on failure.

~~~sh
python3 rehearse-rds-migration.py --database "$db" --target cutover --confirm-write-freeze
~~~

The runner requires the source application role to be NOLOGIN, refuses any
other connections to that source database and requires an empty target. It
compares the source snapshot and target after a single-transaction restore.
In case of failure, leave the public writer stopped until the rollback
decision. Do not rerun against a partially populated target.

Publish the durable activation for that one service and let the approved host
release entrypoint resolve it. It exports the service-specific SecureString and
CA path only for Compose, applies the reviewed override, and still fails closed
if the marker is unreadable. This example runs only after approval and with the
maintenance gate still closed; never hand-export or print the secret.

~~~sh
set +x
python3 scripts/activate-rds-ec2-runtime.py --action activate --service "$service" \
  --purpose cutover --runtime-dir /etc/huellamap/rds-runtime --confirm-activate
python3 scripts/activate-rds-ec2-runtime.py --action status --service "$service"
~~~

The same marker is honored by replacement-host bootstrap, so a new instance
cannot silently start with the old database after activation. Roll back with
`--action deactivate --confirm-deactivate` before restarting the service from
the captured base Compose.

Verify health, RDS TLS, issuer/JWKS, ownership and the migration/history
invariants before releasing the service's maintenance gate. For Reports,
re-enable event processing only after reviewing offsets and outbox state.
Neither cutover changes the compute platform, ALBs, Gateway, frontend,
Kafka, Elasticsearch, n8n, or the university domain.

## Rollback and window

Plan a provisional 10-minute maintenance reservation per service, plus a
separate snapshot wait before the freeze. This is an estimate rather than a
measured cutover SLA. The live freeze, final encrypted backup and controlled
restart have not been timed end to end. Abort the approved window if the
backup or integrity checks are incomplete.

Before any authoritative writes reach RDS, stop the RDS-connected service,
clear its approved activation state with
`activate-rds-ec2-runtime.py --action deactivate --service SERVICE
--confirm-deactivate`, re-enable LOGIN on the old source role, and start only
that service with the previously captured base Compose and
image digest. Recheck its health before reopening traffic. The source-side reversal is ALTER ROLE keycloak LOGIN or ALTER ROLE reports LOGIN, matching the one stopped writer. Then run the base Compose command up -d --no-deps --pull never SERVICE on the application host. After new writes,
keep both sides frozen, preserve a new RDS snapshot and reconcile or reverse
migrate committed changes including sequences and outbox state. Review the
reconciled dataset before reactivating source writers. Preserve both databases.

## HM-37 release contract

A planned database cutover owns the activation state and migration tooling.
Routine service delivery must honor that state and must not provision roles,
restore databases, change connections, rotate passwords, or deploy RDS.
Replacement hosts must apply approved service-specific overrides before
starting affected containers. Feed scoped SecureStrings via the controlled
runner, keep prior validated image digests, and never render secret values
into workflow artifacts. A release can change an app image independently
after its schema compatibility has been reviewed.


## Rehearsal evidence recorded

- The active Identity digest opened the restored database and returned the
  same issuer, authorization, token, logout and JWKS URLs and the same
  public JWKS as the live origin. The copy contained two realms, six
  users, sixteen clients and ten registered redirects. The user ID set and the client/redirect tuples matched the authoritative source in a private fingerprint comparison.
- The active Reports digest returned two public reports and fetched
  both details by the same IDs. Four reports and four image metadata rows
  were present in the restored database. All four referenced S3 objects
  passed HeadObject. No image bytes were fetched. The observed source
  had one non-null geometry, no invalid geometries, eight pending outbox
  records, three successful Flyway rows and no failed_event table.
- Both staged Compose overrides passed config --quiet using a placeholder
  after TLS preflight passed against the restored application roles.
- The canonical QA plan showed no changes. Twelve mocked Terraform
  module tests passed (two RDS, six ECS, four HTTP API). The final restore
  and provisioning commands rejected missing cutover confirmation
  locally before making AWS calls.

## Encrypted snapshot restore drill

Use PowerShell to inspect the eligible encrypted automated QA snapshot and
no-inbound security group:

~~~powershell
.\scripts\test-rds-snapshot-restore.ps1
~~~

After explicit approval for a temporary instance, the same command with
-Execute restores a private copy, checks availability and encryption, and
deletes only the copy it created. It neither changes the source instance nor
opens a database path to the restored clone. The actual exercise restored
PostgreSQL 16.16 to available with encrypted storage and no inbound rules.
Database-content compatibility is evidenced separately by the logical
rehearsal, not by queries against the snapshot clone.

The temporary restore was deleted and the deletion waiter succeeded. The
source automated backup remained active and encrypted. The live cutover
gate remains NO-GO until an authenticated restored-data exercise with
authorized test accounts and a replacement-host activation drill both
pass. The existing active Reports release is at three Flyway migrations.
Treat a change to the six-migration application release as a separate
reviewed deployment.

## Remaining NO-GO gates

1. Authenticated restored-data E2E. Run `scripts/e2e-rds-authenticated.py`
   from the authorized operator host against the restored databases with
   `QA_E2E_USER_A_USERNAME`, `QA_E2E_USER_A_PASSWORD`,
   `QA_E2E_USER_B_USERNAME` and `QA_E2E_USER_B_PASSWORD` set. It uses a
   loopback Keycloak issuer, read-only Reports, PKCE, refresh and logout,
   and requires owner read with a non-owner 403 and an anonymous 401.
   Tokens, passwords and report contents are never printed. QA credentials
   are not present in the repository or this workstation; this gate is
   unexecuted until they are supplied by the approved secret store.
2. Replacement-host activation drill. Launch a replacement EC2 instance
   through the updated launch template, confirm bootstrap and the release
   entrypoint resolve the durable activation marker, and verify the service
   starts against RDS with the per-service SecureString and CA while the
   old database is never used. Deactivate the marker and confirm rollback
   restores the base configuration. This requires operational approval and
   a reviewed Terraform apply of the updated user-data/deploy scripts.

## Backup custodian acceptance before maintenance

The authorized custodian supplies the OpenPGP public key, its full fingerprint
verified independently and the approved restricted ciphertext destination. The
private key remains in the custodian's approved key store, separate from the
database host and the ciphertext destination. Do not upload the private key or
provide it through chat, SSM, or shell arguments.

1. On the source host, use a new private GnuPG home. Review the public key using
   `gpg --homedir "$backup_gnupg_home" --batch --with-colons --show-keys "$public_key_file"`.
   Verify one expected primary fingerprint before import and select the approved
   recipient by full fingerprint. Confirm a usable encryption subkey.
2. Prepare a non-sensitive PostgreSQL custom-format archive from a local empty
   database or one containing synthetic rows. Record its SHA-256. Encrypt with
   `gpg --homedir "$backup_gnupg_home" --batch --trust-model always --recipient "$backup_recipient" --output "$test_ciphertext" --encrypt "$test_archive"`.
   The trust option applies only to the verified fingerprint in the isolated
   public-key ring. Store the ciphertext using the approved destination.
3. The custodian retrieves the test artifact independently and decrypts it
   using the retained private key. Verify the decrypted SHA-256 against the
   original and run `pg_restore --list` on the archive. Record the test result
   and fingerprint without storing the private key or passphrase.
4. During the cutover, stream each frozen source dump into encryption. Before
   enabling writes, verify the final encrypted artifact is recoverable through
   the custodian path and that `pg_restore --list` succeeds. Keep PostgreSQL
   dumps and credentials out of SSM output and Terraform state.

### Maintenance coordination

Before freezing either database, verify that the original healthy app host is
still in service and block routine release jobs. Record the ASG's suspended
processes, temporarily suspend only the Launch process if it was not already
suspended, and verify that no other application instance is starting. Do not
run an instance refresh. Stop the selected service and set its old role to
NOLOGIN as documented above. Keep the ASG launch guard until the tested
activation is in place, or until the old backend has been restored safely on
rollback. Resume only the process suspended by this operation. Verify ASG
health and service-specific marker status after closing maintenance.
