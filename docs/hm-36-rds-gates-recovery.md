# HM-36 RDS gate recovery

## Containment completed

- The disposable instance `i-062feab6f38c28af4` completed cloud-init with the inherited application bootstrap. Both containers had legacy QA PostgreSQL URLs directed at `10.10.10.10` for `keycloak` and `reports`.
- SSM command `80670ae1-4ca0-43d6-8657-f20c98b2afee` stopped both temporary application containers and disabled their restart policies. The healthy ASG instance `i-09e2568a4f42d7f15` was excluded.
- The disposable host had no journal, fixture or accounts file in the previous Gate 1 directory. Check the restored databases for residual fixture ownership and disposable users before another mutation. Recover ownership only from verified evidence.
- After containment, the source PostgreSQL instance showed zero sessions from the disposable host. The outbox showed eight pending records and zero claimed. The disposable container logs contained no publisher or consumer markers. These observations do not rule out all historical writes.
- Terraform destroyed only the disposable instance using the separate OpenCode state. EC2 confirmed it terminated. Both ALB targets, the public health endpoint and the API Gateway Reports listing passed their checks. PostgreSQL, Kafka and Elasticsearch were healthy. n8n and its private TLS proxy were running.

## Pending live gates

- Gate 1 now journals ownership and temporary users before mutation and retains the journal if any required cleanup fails. The corrected runner passed five regression tests. The authenticated restored-data rehearsal is still pending.
- Gate 2 still needs to demonstrate verified RDS TLS, fail-closed activation and persistence after reboot. Use a separate drill namespace for activation and leave live activation markers untouched.
- The reviewed replacement plan at `C:/Users/User/AppData/Local/Temp/hm36-rds-isolated-v2/reviewed.tfplan` creates one EC2 instance with Docker-only bootstrap, 4 GiB RAM, no inbound rules, no target group registration and no application credentials. It contains zero changes and zero deletions. Approval to apply this replacement is pending.
- After approval, verify account `485209667102` and inspect the saved plan again before applying it. Prepare a clone-only Keycloak administrator, verify both isolated RDS destinations and their TLS settings, and pin both QA release images by digest. Use `scripts/run-rds-rehearsal-gate1.py` on the isolated host.
- After both gates, remove the temporary host and drill parameters and confirm both ALBs, API Gateway and persistent services remain healthy. The live cutover decision is NO-GO until the gates pass.

```powershell
aws sts get-caller-identity --profile huellamap-qa --region us-east-1 --query Account --output text
$d = 'C:/Users/User/AppData/Local/Temp/hm36-rds-isolated-v2'
$env:TF_DATA_DIR = "$d/.terraform"
terraform "-chdir=$d" show -no-color "$d/reviewed.tfplan"
# Run only after the replacement plan is approved.
terraform "-chdir=$d" apply -input=false -no-color "$d/reviewed.tfplan"
```

## Approved replacement execution

- The approved plan created only EC2 instance i-04de4ddfee8498b40. No other resources changed.
- Verified Docker-only bootstrap, no containers, 3835 MiB RAM, reachability to the private RDS listener and denied access to EC2 PostgreSQL.
- Rehearsal role preflight verified TLS for both isolated databases. The Reports ownership mapping hash matches the legacy QA read-only inventory, including the pre-existing unmatched owner. No earlier Gate 1 test user remained.
- Gate 2 first pass: both drill-only markers verified PostgreSQL TLS and rejected an invalid CA fingerprint with exit 2. The replacement reboot was requested. Re-run the drill and verify a changed boot ID.
- Temporary marker prefix: /huellamap/qa/rds/drill/i-04de4ddfee8498b40/activation/. Remove both scoped parameters and the temporary EC2 after tests. Gate 1 has not yet bootstrapped a temporary administrator.

- The reboot changed the boot ID. Gate 2 regenerated both overrides from SSM and confirmed TLS to each pilot database. The application startup check is staged at /var/lib/huellamap-rds-drill/activation-apps.sh.
- A clone-only Keycloak administrator was created. Remove it from the restored master realm after Gate 1 journals are clean, using /var/lib/huellamap-rds-drill/cleanup-admin.py with the pinned images exported. Gate 1 first authenticated attempt restored the fixture and removed both disposable users. The corrective rerun is SSM command 120bfb56-efb8-4872-9d1f-0016d5f8e51b.

## Acceptance findings

- Gate 2 passed. The isolated resolver rejected an incorrect CA fingerprint for each service, then reconstructed both overrides from SSM after reboot. Each connection reported server-side SSL active and the pinned Identity and Reports containers returned HTTP 200. Both drill-only SSM parameters were deleted. The real activation prefix remained empty.
- Gate 1 verified two distinct Code + PKCE logins, owner read access, non-owner edit rejection and anonymous /mine rejection. The restored realm and legacy QA both had refresh-token revocation disabled and maximum reuse set to 0. The strict refresh replay assertion blocks the cutover. Neither realm policy was changed.
- Final scoped logout and administrator cleanup run: SSM c36d8100-69a3-4525-91ae-a7334a5e3b83. Before applying cleanup.tfplan, verify the administrator and transient users are absent, the rehearsal ownership hash matches baseline, and no Gate 1 journal remains. cleanup.tfplan was inspected and deletes only i-04de4ddfee8498b40.

## Final status

- NO-GO for live database cutover. Gate 1 rejected refresh replay for 0 of 2 users. Both logout operations revoked the corresponding refresh token. Authorization Code + PKCE and Reports ownership checks passed. Correct refresh rotation through an explicitly approved Keycloak policy change, verify the persistent QA realm, then repeat the restored-data gate before cutover.
- The temporary administrator and both test users were removed. Read-only verification reported zero drill users, matching baseline Reports ownership and eight pending outbox events. No Gate 1 journal or application container remained.
- Terraform removed only i-04de4ddfee8498b40. AWS confirmed that it terminated and its root volume was absent. The isolated Terraform state contains no resources. Both drill markers are absent. The original QA deployment retained healthy targets on both ALBs. Public health and OIDC discovery returned 200. API Gateway returned 200 for anonymous listing and 401 for anonymous /mine.
- Local regression: Nx unit, lint, builds and both integration/E2E targets passed. Maven verified 101 tests. All ten CI/CD suites and the standalone n8n workflow contract passed. k6 listing delivered 79,083 requests, 0% failures, and p95 28.54 ms. Mixed load delivered 1,602 requests, 0% failures, and p95 20.62 ms for listing and 9.80 ms for signing.
- Incremental infrastructure estimate is USD 0.018 for approximately 21 minutes of t3.medium, its gp3 root volume and public IPv4, before any usage-based extras or Academy credits. Existing live database connections were not switched.

## Final security reconciliation

- The live persistent QA realm was inspected and reconciled using Keycloak Admin REST only. The token lifetime changed from 900 to 300 seconds, refresh revocation from false to true, and SSO maximum lifespan from 28800 to 86400 seconds. Maximum refresh reuse remains 0 and SSO inactivity remains 1800 seconds. The issuer, three public clients, PKCE S256, redirects, origins and published JWKS fingerprint were verified unchanged. The repeat apply reported no changes.
- A private, root-only rollback document records the prior policy and non-secret OIDC witness at /var/lib/huellamap-realm-policy/before-hm32.json on the QA application instance. It contains no credentials or private signing keys. The policy update did not perform a realm import, session purge or restart. Previously issued JWTs retain their original expiry.
- HM-37 interface: deliver scripts/reconcile-qa-keycloak-policy.py to the QA application EC2 host via SSM. Run python3 reconcile-qa-keycloak-policy.py --backup /path/to/new-policy-backup.json --expected-issuer https://qa.huellamap.dynv6.net/auth/realms/huellamap to inspect. Add --apply for the approved update. Use a fresh private backup filename per invocation. The script uses the existing running Keycloak administrator only in memory and limits changes to five named realm policy fields.
- A fresh legacy QA Identity database snapshot was restored to keycloak_rehearsal in one transaction, over verified TLS using the rehearsal role. Reports rehearsal records and outbox were not refreshed or modified by this restore. The two temporary network rules sgr-0379808b0b23bbba2 and sgr-01658de1753eda570 were revoked.
- Gate 1 isolated host: i-0570c8844f7d6d07e. Current Gate 1 command: 8f0fb7cc-3d5d-48c2-9673-96fb53b97213. Live web security validation command: 83f45c17-bcf7-402d-8170-5bc75d66a7dc. Poll both. The live probe retains /var/lib/huellamap-realm-policy/live-auth-cleanup.json only if user cleanup fails. Gate 2 was accepted and not repeated.

### Final security acceptance result

- GO to schedule the controlled QA RDS cutover. Gate 1 passed on the fresh Identity restore under the corrected policy. Gate 2 remains accepted from the previous execution. The cutover still requires the operational write freeze, synchronized final backups and restoration, integrity comparisons and explicit rollback decision points in the QA cutover runbook.
- Live QA web-client protocol probe 5720f81e-6a33-4d64-b681-ffb7fc29d32c verified two PKCE logins, 300-second access tokens, rotation, replay rejection and logout revocation. The deployed frontend callback returned HTTP 200. All 85 local frontend tests passed.
- Restored-data command 8f0fb7cc-3d5d-48c2-9673-96fb53b97213 verified two users, owner reads, non-owner edit rejection, anonymous rejection, two of two replay rejections and two of two logout revocations. The disposable users and clone-only admin were deleted, report ownership matched baseline, and all eight pending outbox rows remained. The original QA database also reported four reports, eight pending events and zero live probe users.
- Terraform removed only i-0570c8844f7d6d07e. AWS verified the instance terminated and the root volume was absent. Both scoped transfer rules were revoked and both SSM drill and real activation prefixes were empty. The original target remained healthy on both ALBs, public health and discovery returned HTTP 200, API Gateway public listing returned 200 and protected listing 401, and n8n health returned 200. PostgreSQL, Kafka and Elasticsearch remained healthy.

### Live cutover preflight stopped on 2026-12-09

- No maintenance window began. The live EC2 PostgreSQL backend remained authoritative for both services. No runtime roles, activation markers, routing, releases, or infrastructure were changed.
- The active QA ASG referenced Launch Template version 5. The decoded embedded release library and deployment script lacked the RDS activation resolver. The current ASG host's installed deployment and release scripts also lacked it. The isolated Gate 2 remains passed; it did not certify the currently active bootstrap installation.
- The canonical QA plan proposed zero additions, two in-place changes and zero deletions. It updated the Launch Template user data and the ASG version reference. The plan also reported external drift for the data EC2 instance without proposing a change to it. The plan was not applied.
- The two cutover SecureString parameter names were absent. The data host reported zero GPG public keys in the root keyring, so the cutover runbook's approved encryption recipient could not be verified. The manual pre-cutover snapshot and final encrypted source backups remain pending.
- RDS was available and encrypted, with seven days of backup retention, a recent restorable time and approximately 17.1 GiB free. Both ALB targets remained healthy. Public QA health, OIDC discovery and API Gateway public listing returned 200. API Gateway rejected anonymous /mine with 401. Source Keycloak still reported the reconciled HM-32 policy. PostgreSQL, Kafka and Elasticsearch reported healthy, and private n8n health returned 200.
- RDS activation shell assertions, seven publisher tests and five Gate 1 recovery tests passed. Resume with a separately reviewed bootstrap rollout that preserves the healthy ASG member, explicit destination provisioning and a verified approved encryption recipient. Confirm these checks before taking either service's write freeze.

### Operational preflight remediation

- Resolver rollout plan reviewed: only Launch Template user data and the ASG version reference change in place. The ASG has no instance refresh configuration. Saved plan: %TEMP%/hm36-resolver-rollout.tfplan. Current-host install command: 11777398-94cd-4504-a50d-0b80b81e0d6a. The install uses the deployment lock and backs up the old scripts without restarting containers.
- There is no verified approved GPG recipient on the source host or configured HuellaMap backup KMS alias. The operator has been asked for the approved public key, full independently verified fingerprint and restricted ciphertext destination. Do not start maintenance without a verified custodian recovery test.
- Provisioning completed for empty cutover databases and dedicated SSM parameters. TLS, cross-database denial and PostGIS validation passed. Created RDS pre-cutover snapshot huellamap-qa-hm36-precutover-20261209-232300. Wait for available before maintenance. No live activation markers published.
- Terraform applied only the ASG and Launch Template updates using 14,052 bytes of gzip-compressed user data. The first uncompressed attempt was rejected before AWS made changes.

- ASG now points to Launch Template v6. No instance refresh exists and i-09e2568a4f42d7f15 remained healthy. Both embedded scripts matched the installed LF-only script hashes. On the current host, both services remained configured for legacy PostgreSQL with absent live markers. Invalid activation in a stubbed resolver invocation failed closed for both services.
- The canonical post-rollout plan returned no changes. All ten CI/CD regression suites passed. The two cutover SecureStrings are present at version 1. The two ALB targets and existing public QA endpoints remained healthy.
- Backup custodian challenge: %TEMP%/hm36-backup-custody-test/synthetic.dump. This is a PostgreSQL custom-format archive with synthetic data only, validated using pg_restore --list. Plaintext fixture SHA-256: c5a11bd0b095324dec5d05ca81afbb209ba71217d17cb93de01d91f73aee8d1e. The approved recipient and storage destination are still pending, and no encryption/decryption round trip has been performed.

- The encrypted destination snapshot huellamap-qa-hm36-precutover-20261209-232300 reached available at 100 percent. Source checks showed the original application roles still allowed to log in, four reports, three successful Flyway migrations, eight pending outbox events and the HM-32 policy. Both live image digests remained unchanged. Both ECS pilots have zero running and pending tasks.
- Cutover override staging was first rejected during the RDS backing-up state by the existing availability guard. The bounded retry (SSM command 2d38b284-b4f9-4065-b91e-39bfb724b3b5) waits for RDS availability before staging. Verify both Compose configs passed before maintenance.

- Stage retry succeeded for both services. The cutover Compose files and CA bundles are prepared under /etc/huellamap/rds-runtime, with verify-full readiness and Compose config --quiet verified. No live activation marker exists. Source-side writes continue normally and no service was restarted.
- Stop before maintenance. Resume with the approved custodian public key, independent full fingerprint, allowed ciphertext destination, and successful custodian decryption of the synthetic archive. Then verify the snapshot remains suitable and run the service-by-service cutover procedure.

### Custodian recovery check

- The authorized user approved C:/Backups/HuellaMap/qa as the ciphertext destination and supplied the public OpenPGP key. The supplied file and the local public keyring matched primary fingerprint 9D083D8AC9EE814423A33FDD31CDFF50005ED26C and encryption subkey A7141B5C7027D3F8E2FF4A30BF454E82E608B425. The challenge used the exact encryption subkey from a temporary public-key-only keyring.
- The challenge is C:/Backups/HuellaMap/qa/HM36-synthetic-recovery-test.dump.gpg. The PostgreSQL archive contains a synthetic canary and passed pg_restore --list before encryption. Expected plaintext SHA-256: 2EABD824124251D1B0117122A6760E0AA5FCDFD554351595F3B7292A690BA216. Ciphertext SHA-256: 604657636DC7768BD785B057A99E3CACB48C2D3006B0B3553A1778969545E95B.
- Pending manual custody acceptance: the user decrypts the fixture with their private key and confirms the recovered SHA-256. No private key or passphrase was accessed. Do not start maintenance until the recovery result has been verified.
- Approved live maintenance started at 2026-12-09T23:41:48.7118194Z. Ten-minute deadline 2026-12-09T23:51:48.7118194Z. Only the ASG Launch process is suspended. Custodian is available and requires both final archive hashes before any writes reopen. Restore old service and resume Launch before the deadline if verification fails.
- Writers for both services stopped, both old roles are NOLOGIN, both encrypted archives copied and ciphertext checks matched. Local paths C:/Backups/HuellaMap/qa/HM36-QA-final-keycloak.dump.gpg and HM36-QA-final-reports.dump.gpg. Await both custodian plaintext checks. Temporary rules ingress sgr-0383680b6d8339701 and egress sgr-001353a122a2dfa30. Deadline 2026-12-09T23:51:48.7118194Z. No RDS activation published yet.
- Both final RDS restores completed and matched source inventory and fingerprints. SSM e9791622-2de4-467b-a7b0-868cb3bc6bde. No RDS application writers started.

### Live QA cutover completed on 2026-12-09

- The custodian-decrypted files matched both independently captured plaintext hashes and both PostgreSQL custom-format archives passed pg_restore --list. Ciphertexts are retained in C:/Backups/HuellaMap/qa/HM36-QA-final-keycloak.dump.gpg and C:/Backups/HuellaMap/qa/HM36-QA-final-reports.dump.gpg. The EC2 transit copies were removed. The recovery procedure was run without accessing the private key or passphrase.
- The public route guard started around 23:42:14 UTC. Both writers stopped at 23:43:14 UTC. Identity's restored container was healthy at 23:46:57 UTC, and Reports at 23:47:19 UTC. Both public routes reopened at 23:50:41 UTC after custody and application checks passed. The common public maintenance period was approximately 8 minutes 27 seconds.
- Both restores matched source counts, constraints, indexes and sequences. Identity also matched realm, user, credential, client, redirect and signing component records. Reports retained 4 reports, 3 successful Flyway migrations and 8 pending outbox events. Report/image and outbox fingerprints matched the source inventory. Temporary user checks verified preserved issuer/JWKS, Authorization Code + PKCE, 300-second tokens, refresh replay rejection, logout revocation, authenticated listing, non-owner rejection, anonymous rejection and authorized S3 download.
- Both durable cutover markers are active at version 1. The original Identity and Reports image digests remain in use on EC2. Verified TLS was observed on all three Identity RDS sessions and all eight Reports RDS sessions. Source roles remain NOLOGIN with zero application sessions. Both original databases and persistent storage remain intact.
- Launch was resumed on the same healthy ASG member with Launch Template v6. Both ALBs remained healthy. Public health/discovery and API Gateway public listing returned 200. Anonymous protected listing returned 401. PostgreSQL, Kafka, Elasticsearch and n8n remained healthy. Both ECS pilots were at zero. Scoped restore rules and the transient Nginx guard were removed. Flyway and Reports automation remain paused pending outbox and Kafka offset review.
- The RDS databases are authoritative after reopening. A reverse transition now requires a new write freeze and reconciliation or reverse migration. Do not restore source LOGIN or remove either activation marker as part of a routine HM-37 deploy.

### S3 access from Fargate

- The live EC2/RDS baseline remains in place. Native Reports task role remains unavailable under the observed Academy IAM restrictions. Existing LabRole is broad and remains unsuitable as an application task role.
- Isolated PoC proved LabInstanceProfile could self-assume LabRole with scoped STS S3 credentials. The scoped session denied an actual outside-prefix PUT and unrelated SSM request. mTLS broker and Java ObjectStorage contract tests passed against a dedicated private Amazon S3 bucket. Missing and unauthorized client identities, invalid namespace, tampered signatures, expired URLs and excessive TTL were rejected.
- Removed the dedicated bucket and the disposable EC2 plus root volume. Public QA and API Gateway returned 200, both RDS markers stayed version 1, and both ECS pilots remained parked. No changes to live applications, S3 policies, RDS, or event processing.
- Candidate is a dedicated private EC2 storage broker with scoped STS and no AWS identity in the Reports task. Full Fargate networking, full Reports acceptance, performance/availability and an enforced IMDS boundary remain preconditions. Obtain explicit approval before introducing any permanent path. See docs/hm-36-s3-fargate-access.md for evidence, cost and migration sequence.
- New SDK broker PoC started. Disposable bucket: hm36-qa-storage-poc-485209667102-c6d7c37d. Standalone Terraform state C:/Users/User/AppData/Local/Temp/hm36-rds-isolated-v2. No live QA roles, RDS markers or resources altered.
- SDK broker disposable EC2: i-018fde35494c141ec. Do not leave running after the isolated test. No ingress or application target registration.

### SDK storage intermediary and isolated Fargate follow-up

- The repository now has an opt-in mTLS ObjectStorage adapter, a QA-synthetic AWS SDK broker and separated systemd credential and request workers, and a standalone zero-to-two-task Fargate topology. Maven and Terraform tests passed.
- Disposable broker evidence: non-root cgroup cannot reach IMDS, actual scoped STS denies unrelated SSM and out-of-prefix S3 operations, synthetic S3 operations/presigning passed, invalid TLS and expired credentials failed closed, certificate and STS generations rotated while eight concurrent operations succeeded, and a stopped broker recovered after restart. See docs/hm-36-s3-fargate-access.md for exact metrics and remaining gaps.
- Temporary i-018fde35494c141ec, root EBS and hm36-qa-storage-poc-485209667102-c6d7c37d were removed. QA still has both original digests, both RDS activation paths, zero original postgres app sessions, eight outbox rows pending, two healthy ALB targets and both prior ECS clusters at zero tasks. Canonical QA plan: no changes.
- NO-GO for permanent deployment. The isolated Fargate acceptance run and 1-to-2-to-1 scaling were not performed. Prepare dedicated RDS, synthetic OIDC, test ECR digest and actual private task credentials/connectivity before resuming the approved isolated Fargate pilot. The existing API has no private presign, image replacement or delete operations.
- Full ECS acceptance foundation state: C:\Users\User\AppData\Local\Temp\hm36-full-acceptance-foundation. Reviewed 12 isolated creations, zero updates/deletes. The apply is in progress. Retain state for cleanup if any operation fails.
- Isolated Reports RDS and schema verified. Workload state: C:\Users\User\AppData\Local\Temp\hm36-full-acceptance-workload. Dedicated Reports digest sha256:2ffea464f8c184af770f14ab9dd3e95c013d71048f6e0f16d0aa858b075ea8f7. S3 Terraform read s3:GetBucketObjectLockConfiguration explicitly denied by Academy SCP. Bucket ownership, public block and TLS-only policy configured via supported S3 operations. Cleanup the bucket separately if not recorded in state.
- Identity standalone state: C:\Users\User\AppData\Local\Temp\hm36-full-acceptance-identity. Applying 13 isolated creations only. No task role. Existing validated digest and JDBC discovery.
- Isolated Gateway state: C:\Users\User\AppData\Local\Temp\hm36-full-acceptance-gateway. Applying 17 creates. Reuses existing VPC Link read-only, no QA routes changed. TLS name verified with existing certificate on new listener.

- Actual Fargate evidence: Reports passed with one and two tasks, owner/non-owner, consent, signed S3 and signature expiry/tamper. The two-task task IDs and ALB target IPs were independent of Identity scaling. The broker certificate and STS session rotated against running ECS tasks. Controlled outage retained 403 for non-owner, failed the authorized download closed with 500 and recovered in 3453 ms. Keycloak discovered shared issuer/JWKS and passed cross-node PKCE/refresh/replay/logout after synthetic HM-32 Admin REST reconciliation.
- Gateway isolated ID nne49z9gxj, VPC link 94kkvj, state %TEMP%/hm36-full-acceptance-gateway. Real QA existing Gateway and VPC Link remained unchanged. Cleanup order: Gateway state, workload and Identity states, synthetic S3 namespace and isolated SSM parameters, then foundation state. The foundation S3 bucket is managed separately due the Academy S3 GetBucketObjectLockConfiguration SCP denial.
- Removed the synthetic bucket and 11 synthetic images after both services drained; removed the five pilot SSM parameters. The denied S3 object was removed from the temporary local Terraform state only after bucket absence was verified.

### Full ECS acceptance closure

- The isolated Gateway, Identity, Reports and foundation stacks were destroyed. The synthetic S3 bucket and its 11 images, the five pilot SSM parameters, and the temporary RDS instance, EC2 broker, ECR repository and networking were removed.
- The live public QA endpoint returned 200. Both original ALB targets were healthy, and the original API Gateway returned 200 for public requests and 401 for an anonymous protected request. Identity and Reports retained their live release digests and verified RDS TLS activation. Eight pending outbox events remained intact. Existing ECS pilots were at zero tasks.
- The canonical QA Terraform plan proposed no resource creations, updates or deletions. The only drift was the persistent instance public IP and its derived output. No canonical apply was performed.
- Isolated Reports, clustered Keycloak, automatic Reports scale-out and the Gateway path passed. Reports was returned to one task manually before cleanup. Running Reports tasks survived broker server certificate and STS rotation. Live renewal of the Fargate client certificate and redundant broker failover still require validation.
- NO-GO for definitive migration. Permanent broker deployment and acceptance of residual EC2 LabRole exposure require explicit approval. See docs/hm-36-real-ecs-acceptance.md for evidence, the proposed cutover and rollback, cost and HM-37 follow-up.

### Final QA cutover authorization and preflight (2026-12-10)

- QA-only approval now covers residual LabRole host risk for the redundant S3 intermediary. The live cutover is conditional on the remaining acceptance gates.
- The caller matched account 485209667102 in us-east-1. The HA pilot root passed Terraform formatting and validation. The preview plan contained 18 creations, zero updates and zero deletions. The plan used the VPC default group as a plan-only input and must never be applied. Regenerate it with the dedicated isolated Reports client group.
- The optional pilot configures two broker instances in separate Availability Zones and an internal TCP NLB. TLS terminates on the broker, preserving mTLS. The listener and broker ingress are restricted by security-group references. The TCP health check cannot detect invalid TLS material or invalid STS credentials on a process that still listens.
- The existing Reports adapter can reload changed PKCS12 files. Fargate currently installs the client certificate once from task-injected secrets. A secure publisher and atomic in-task delivery mechanism must be implemented and tested before retiring the initial certificate.
- Close the gap with continuous authenticated image traffic, stop each broker independently, and verify the survivor and restoration. Deliver a renewed client identity to an unchanged Fargate task, verify the new certificate and expiry of the old one, and cover expired credentials while the broker still listens. Use a dedicated client SG and a synthetic bucket namespace. Automatic scale-in is required if the selected production-like QA scaling policy enables it.
- Live Identity and Reports routing, RDS writers and EC2 rollback capacity were untouched. No apply or traffic cutover was performed. NO-GO until the outstanding runtime evidence is recorded.

### Preliminary HM-37 review order

1. Infrastructure and private networking: RDS, ECS, API Gateway, broker isolation and HA, and the QA Terraform interface.
2. Identity and Reports runtime: immutable artifacts, service-specific activation, storage adapter, and contract and application tests. Split Identity and Reports if either review grows independently.
3. Deployment and verification: shared release tooling, affected-project orchestration, automation and reproducible E2E and k6 validation. Recount against dev before opening each PR and split along these dependencies near 70 files. Keep frontend changes in a later PR only if an actual compatibility fix is required.

### HA execution checkpoint

- Reviewed the isolated 20-create plan with dedicated Reports client security group in %TEMP%/hm36-ha-plan/ha.tfplan. The isolated apply is starting. Do not apply any canonical QA plan. Inspect the state and apply.log before attempting recovery or cleanup.

- Isolated apply created the NLB, listener and broker instances i-00910d54cbf348b64 and i-057657b3fef8efe0a. State and apply log remain under %TEMP%/hm36-ha-plan. The private NLB accepts port 8443 only from sg-0f5c5789824fdea78.
- Created synthetic bucket hm36-qa-storage-poc-485209667102-a3612f10 with public access blocked and a TLS-only policy. Created two encrypted broker bootstrap parameters at /huellamap/qa/hm36-ha-pilot/broker-0 and broker-1. These and the bucket are outside the Terraform state. Bootstrap SSM invocation IDs: 35e0969f-8a16-4321-87a7-7083bd5426d3 and 08c4eee2-4d5d-45e7-92c6-1e161e12b152.
- Reports immutable pilot image pushed to the isolated repository with manifest digest sha256:ba2a96e825fb4e9b62c90a2fe548941b0a5f7e0b11da70aeb716801855079f94. No live route or database connection has been switched.

- Foundation apply completed with 20 additions and zero updates or deletions. Both NLB targets became TCP healthy. The isolated schema bootstrap preserved the partial database and initialized a new database using verified RDS TLS.
- Starting the isolated Reports workload from %TEMP%/hm36-ha-workload/reports.tfplan. The reviewed plan contains 20 isolated additions. The workload attaches the HA-specific client security group and points to the NLB. Inspect workload state and apply.log before recovery.

- The Reports isolated workload apply completed with 20 additions. Preparing encrypted EFS certificate delivery via a dedicated access point and network policy. Reviewed plan certificate-delivery.tfplan contains 10 isolated additions, no updates or deletes. The publisher uses IAM authorization and ECS receives a read-only TLS mount without a task role.

- HA live pilot: the isolated Reports task and its application target were healthy. Authenticated synthetic upload and owner download confirmed real S3 readiness. Across both independent broker stops and restorations, 263 of 287 reads returned the expected bytes. The remaining 24 returned 500, with p50/p95 49.5/131.4 ms among successful reads. Final observed recovery after A stopped was 20.675 s, and after B stopped 28.634 s. Both nodes were restored.
- Verified mTLS controls against the real broker: valid certificate 201, trusted certificate with unauthorized client SAN 403, and expired certificate TLS failure with no HTTP response.
- The EFS incremental apply added ten isolated resources. The IAM-authenticated EFS publisher mount on i-00910d54cbf348b64 repeatedly returned mount.nfs4 access denied, exit 32, including after removing an unsupported EFS condition. TLS-only read access through the same access point succeeded. LabRole policy simulation returned allowed for ClientMount and ClientWrite, so an Academy policy denial is not established. The running ECS task did not receive a renewed certificate.
- NO-GO for real cutover. Public QA health remained HTTP 200, both original ALBs were active, and the original Gateway e7do992yti was present. No maintenance window was opened and no production-path routes or live database connections were changed. Starting cleanup, workload state first, then synthetic S3/SSM and foundation. Inspect both temporary Terraform roots before resuming.

- Both test STS credential files expired together for 12 seconds. The pilot rejected 23 of 23 reads while both were expired. All 67 reads after restoration succeeded, first success 0.577 s after recovery. Credentials stayed on the isolated nodes.
- Deleted the synthetic bucket and eleven pilot SecureString parameters. Removed the pilot PKI private files from the local temporary directory.

- Reports workload cleanup confirmed 20 deletions. Starting the verified 30-resource foundation destroy in %TEMP%/hm36-ha-plan with the isolated RDS, brokers, load balancing, EFS and network state only.

- QA verification after experiments: public health 200, unchanged API Gateway e7do992yti listing 200 and anonymous protected request 401. The canonical Terraform plan JSON contains zero managed changes. The pre-existing data_public_ip output drift remains. No maintenance or rollback was needed.
- Four Terraform fixture tests passed, including read-only certificate mount, no application AWS role or injected PKCS12 in EFS mode, and no direct storage SG path in HA mode. EFS publishing remains blocked in AWS even though the plan-level tests passed.
- Estimated pilot cost: USD 0.06-0.15 before Academy credits, based on observed short-lived usage of two t3.medium brokers, one Fargate task, a disposable RDS instance, two load balancers, EFS, and minor storage and API charges. This is not a billing measurement.
- Recovery target for the next isolated test: diagnose the authenticated NFS mount denial for the approved publisher or replace that delivery mechanism with an equivalently narrow authenticated publisher. Then demonstrate atomic renewal on the same running task and improve broker transition error handling before reconsidering the live cutover. Keep the Fargate read mount, storage authorization, and live EC2 rollback path intact.

- Cleanup complete. The isolated Reports workload and HA foundation removed 20 and 30 resources respectively, and Terraform state list returned zero entries for both roots. The only remaining RDS instance was the original available QA database. No commits, pushes, or pull requests were created.

### Independent delivery continuation (2026-12-10)

- Identity: verified the real QA Keycloak 26.8.2 image, public issuer and current JWKS dependency. Reports resolves the old Keycloak container by Docker DNS for JWKS. A read-only command from the active Reports container confirmed the intended HTTPS JWKS endpoint works with certificate verification and returns the same two public keys. Do not stop EC2 Identity before the same-digest Reports configuration switch and authenticated gate. The live ECS task, routing and rollback conditions were not exercised. QA Identity remains on EC2 independently of the S3 blocker.
- Reports certificate renewal: the archived test showed authenticated EFS mount denial before POSIX file writes, while TLS read-only worked on the same access point and user mapping. CloudTrail lookup confirmed filesystem and policy management events, with no ClientMount authorization event in the results. IAM policy simulation does not resolve the runtime failure. Same-task renewal remains unverified.
- Reports failover: previous AWS data remains 24/287 failures, with convergence in 20.675 and 28.634 seconds. The current adapter retries only GET once on temporary upstream or connection failures, with a fresh connection and a six-second attempt cap. Write and delete requests are not retried by the adapter. TLS failures stay fail-closed. The local HTTPS regression passed. No new AWS fault-injection measurement exists for this revision.
- Reports and API Gateway: neither cutover was applied. The existing Gateway returned 200 for the public listing and 401 for anonymous access to the protected listing. Both live services still use their existing deployment.
- Independent HM-37 inventory completed against origin/dev 191f845710396ed2d5c6b647224bbb2178bbf642. The proposed PRs contain 59, 16 and 31 delivery files. Totals exclude the standalone inventory artifact. See docs/hm-37-delivery-inventory.md and docs/hm-36-independent-delivery.md. No branches, commits, pushes or pull requests were created.

- Follow-up validation: all 104 Reports Maven tests passed, including the HTTPS retry regression and 46 PostgreSQL-backed functional tests. The active Reports container confirmed two identical local and public JWKS keys over verified HTTPS. No browser or authenticated live cutover test was performed in this continuation.

### Live Reports JWKS prerequisite for Identity ECS

- Updated only OIDC_JWKS_URI to canonical verified HTTPS in the QA Reports SecureString, version 5. The Launch Template v6 replacement bootstrap reads that durable service parameter while applying the independent RDS activation markers. No replacement was triggered.
- First Compose recreation omitted the RDS overrides and caused a temporary Reports 502. The attempted config was rolled back and Reports was recovered by loading both approved activation markers with the deployment helper and recreating Reports only. The legacy application roles remain NOLOGIN. The successful command verified every other Reports environment value and its immutable digest were unchanged.
- Disposable QA account passed real Authorization Code with PKCE, issuer and JWT signature/audience, authenticated Reports HTTP 200, refresh rotation, replay rejection and logout. This was an HTTP OIDC test, not an existing browser session carried across a cutover. Synthetic accounts were cleaned up.
- Both services still run on EC2 and the original Gateway is unchanged. The Identity cutover was not started. Before starting a live ECS writer, implement and verify the durable EC2 startup interlock and its rollback so Launch Template v6 replacement cannot re-enable the Identity writer. Verify browser continuity and review the canonical Identity task and route plan independently of Reports S3 work.

### QA compute interlock staged with Identity still on EC2

- Initialized /huellamap/qa/compute/activation/identity-service, version 1, as ec2. Installed the new guard on the existing host without recreating containers. The instance role successfully read the marker.
- QA deployment consults the explicit marker before Compose and RDS setup. ec2 retains Identity, ecs delegates it while retaining Reports, and missing or invalid data aborts the deployment. Linux deployment assertions passed, including ECS delegation, missing/invalid marker rejection and rollback to EC2. This is a fixture rollback test.
- Applied the reviewed canonical Terraform plan of two in-place changes to the application Launch Template and ASG version reference. Result 0 added, 2 changed, 0 destroyed. ASG stayed at one healthy instance i-0c2805bf5d7bbcb49, now pointing at LT v7. Verified the guard in both embedded bootstrap payloads. QA health, Reports, and discovery remained HTTP 200.
- The live marker remains ec2. Before enabling ECS, fence QA deployment workflows that still upload older branch copies of deploy-services.sh and release.sh. They could bypass the marker. Stage and review the live Identity task, RDS-only access and HTTPS /auth forwarding; establish a disposable authenticated browser session; and prove the rollback procedure without concurrent writers. No maintenance or traffic switch was started.

### Canonical Identity ECS staged and legacy port fence installed

- Canonical QA Identity infrastructure applied with 14 additions, zero updates or deletions: ECS service/task definition, private IP target group, logs, ALB-to-task rules, two clustering ports and dedicated task-to-RDS connectivity. The deployed service is ACTIVE with zero desired, running and pending tasks and no attached load balancer. The task uses the live Keycloak digest, same issuer, RDS keycloak database and role with pinned RDS CA and verify-full, and a service-specific SecureString. LabRole is execution-only.
- The active EC2 host now has a systemd socket fence for the fixed loopback 8081 port used by legacy Compose, independent of the uploaded deployment script. Docker startup requires evaluation of the durable marker. Only explicit ec2 releases the socket. This fences the known legacy deployment path, not arbitrary root changes. The real host passed a Docker bind rejection and release test on a separate loopback port using a disposable shell-only container, with no database writer or credential. The installer was verified on the current host with ec2 active and no Docker restart.
- Applied two in-place Terraform updates for the fence in replacement bootstrap, no creates or deletes. The ASG now points to LT v8, current instance i-0c2805bf5d7bbcb49 remains InService and healthy. Terraform denied a nonzero ECS plan while the live marker remained ec2. The activation plan is never applied before the old writer is confirmed stopped and the production-path loopback socket is held.
- Public QA health, Reports listing and Keycloak discovery remained 200. No maintenance or traffic switch started. Confirm a browser session exists before any cutover. Full writer handoff/rollback remains unexercised. Hold the deployment lock for the EC2 stop and fence confirmation, then plan/apply ECS activation; for rollback route back only after scaling ECS to zero and confirming tasks stopped, then set ec2, release the socket and restart the existing pinned EC2 Identity container with its current RDS configuration.

### Live Identity cutover checkpoint

- The initial attempted window proved the rollback path without a Fargate writer. The EC2 container was stopped and the port fence held. A PowerShell multiline assertion misread the successful fence output and triggered rollback. ECS remained at zero; the existing EC2 container was restarted using its unchanged verified RDS configuration and discovery returned 200.
- Corrected the evidence assertion and fenced EC2 again at 2026-12-11 02:25:51 UTC. Only after the socket and stopped container were confirmed did the marker change to ecs. Terraform applied one HTTPS listener rule and one ECS service update, with zero deletions. The rule forwards the existing HTTPS host /auth and /auth/* to the dedicated IP target group. No other route changed.
- Canonical discovery returned 200 through Fargate. One healthy target and ECS running count one were jointly confirmed at 2026-12-11 02:28:03.254 UTC, 132.254 seconds after the second window started. The canonical QA configuration records desired count one and auth forwarding enabled. EC2 Identity is retained stopped for rollback; Reports and frontend remain on EC2.
- Keep the browser continuity check pending until the operator confirms the pre-cutover private-window session. No credentials or tokens are required in chat.

- Independent scaling passed in AWS. Identity reached two healthy Fargate replicas in 84.6 seconds, one in us-east-1a and one in us-east-1b, both using the same pinned digest. Discovery, JWKS and public Reports returned 200 during the two-task phase. The service returned to one healthy task. Reports retained its identical EC2 container ID and start time, pinned image digest, verified RDS TLS configuration and canonical HTTPS JWKS before and after scaling. The stopped EC2 Identity container and active socket fence were confirmed during both witnesses.
- Automated post-cutover refresh rotation and replay were not performed. Automatic approval review declined the administrative credential source for a disposable-user check; no credentials were read. Browser verification requires the operator to confirm the already-open session.

### Manual browser continuity accepted

- The QA operator confirmed that the same authenticated private-window session remained authenticated after the live Identity ECS cutover without another login. Record this as manual session continuity evidence.
- Live Identity remains on ECS, Reports on EC2, and neither active RDS database was changed. The overall Identity acceptance remains open pending a separate authorized disposable-account check after cutover for refresh rotation, replay rejection and logout. Do not read credentials from the retained EC2 container.

- Added an opt-in login-mode post-cutover test using the existing QA OIDC runner. It checks live authenticated Reports, token lifetime, refresh rotation, replay and logout with a pre-existing authorized disposable account. No local disposable credentials were available. No administrative credentials were accessed. Full Identity acceptance is pending this check.
- Implemented and locally tested the Reports CSR signer core. It verifies proof of possession and restricts signing to P-256, a fixed Reports client SAN, clientAuth-only usage and a bounded lifetime. Three local tests passed. Broker authentication, signer process separation, task-side key generation and atomic installation, and the same-ARN Fargate acceptance remain pending. Do not enable the signer directly on the public or storage endpoint.
- Existing failover evidence and thresholds still govern. Production-path storage routing was not changed, and the targeted AWS failover rerun with the bounded GET retry remains pending.

### Identity ECS live migration accepted

The QA operator ran the post-cutover runner against live QA using an
authorized disposable account and reported successful discovery and issuer,
existing-account login, Authorization Code with PKCE S256 and state/nonce,
JWT validation, authenticated Reports, refresh rotation and rejection of
the previous refresh token, and logout revoking the current refresh token.
Together with the earlier manual private-window session continuity and
independent scaling evidence, this completes the live Identity ECS
acceptance. The post-cutover runner result is operator-provided evidence.
No credentials or tokens were collected.

### Reports CSR and Windows runner readiness

- Local integration passes through the existing mTLS broker, Unix peer UID
  verification, DER CSR proof of possession, fixed Reports SAN, separate
  signing process, certificate policy validation and atomic task-local
  PKCS12 replacement. The integration test then renews again with the new
  identity and confirms that an unauthorized client cannot replace its
  keystore. Three issuer-policy tests and five Terraform fixtures passed.
- The opt-in pilot sidecar shares the task-local identity volume with Reports
  and uses explicit CA configuration. The existing Java adapter reloads
  changed PKCS12 bytes on requests. No Fargate same-ARN CSR run or new AWS
  failover measurement has been completed. Reports stays on EC2.
- HM-37 Windows runners must resolve openssl.exe from PATH before invoking
  tests/identity/test_oidc_integration.py. The runner uses it for JWT
  signature verification. Validate with Get-Command openssl -ErrorAction Stop
  and openssl version. If Git for Windows provides OpenSSL, prepend its usr/bin
  for the current PowerShell process. Linux CI should verify openssl version
  before the test. Never debug by printing tokens, request headers, or passwords.

### Isolated CSR pilot execution contract

Build the renewer from infrastructure/storage-broker/renewal.Dockerfile and
publish it by digest alongside the updated Reports image in the isolated
ECR repository. Configure csr_renewal_image on reports-storage only, with
the dedicated private NLB path. Do not combine CSR and EFS modes.

On each isolated broker, enable hm36-storage-issuer with its own non-root
user and a signing-key directory readable only by that user. Set
REPORTS_RENEWAL_BROKER_UID to the broker service's numeric UID. The issuer
has only the Unix socket address family. The broker must neither read the
signing key nor have broad storage credentials. Enable
REPORTS_CSR_RENEWAL_ENABLED=true only after the socket, certificate and
separate signing identity are verified. The broker's TLS client CA bundle
must accept both the initial client credential and subsequent renewal CA
during transition. The renewer receives the public issuing CA only.

For same-task proof, use an initial synthetic client certificate with less
than six hours remaining so the renewer acts immediately. Record the task
ARN, start time, initial and renewed public certificate serials, atomic
file replacement and a successful authenticated photo read after removing
the initial issuing CA from the broker client trust. Never write keys,
PKCS12 files, passwords or authorization tokens to test output. Then run
the existing authenticated HA probe against each node outage. Apply the
published 1 percent maximum failures, 10 second maximum recovery and
exact-byte integrity criteria. Remove all synthetic resources before any
real Reports migration.

Identity acceptance is closed. Reports AWS runtime and failover acceptance
are still open. The optional renewer image built and its CLI smoke test
passed. Live Reports traffic and API Gateway routes were not changed.

### Reports CSR AWS acceptance in progress

- Reviewed isolated foundation state %TEMP%/hm36-ha-plan and the 20-addition csr-foundation.tfplan. No existing QA resource was included in the apply. Review csr-foundation-apply.log and the state before retrying or cleaning up.

- Both isolated CSR brokers started via SSM. The issuer process is intentionally stopped until the initial authenticated read establishes the renewal baseline. Dedicated synthetic bucket and parameter names are recorded in %TEMP%/hm36-ha-plan/csr-resources.jsonl.
- Isolated RDS schema passed; applying the 20-create Reports workload from %TEMP%/hm36-ha-workload/csr-workload.tfplan. The reviewed definition runs one task with a local identity volume, a CSR renewer and no AWS task role.

- CSR pilot temporary EC2 nodes: i-0762ce70c01e783b8 and i-008140af73e48148a; NLB DNS: hm36-full-acceptance-broker-e3da023825a5b820.elb.us-east-1.amazonaws.com; bucket: hm36-qa-storage-poc-485209667102-fa6fe472. Both broker and scoped-credential services started via the recorded SSM invocations. Workload and foundation state remain separate. Resume from csr-acceptance.log and csr-ssm.log, or tear down the reviewed workload first and then the foundation. No protected QA traffic is involved.

### Reports CSR and failover acceptance result

- CSR passed in actual AWS on the same running Fargate task 802fce7c19ce4f66b293282be523d59d. The authenticated photo was readable before renewal, then both brokers removed the initial client CA. All eight authenticated reads afterward returned the exact original bytes with HTTP 200 and the task ARN unchanged.
- With the bounded GET retry active, stop of i-0762ce70c01e783b8 returned 241 exact reads and 10 HTTP 503 out of 251 attempts (3.98%, 25.247 s recovery, 154.2 ms successful p95). Stop of i-008140af73e48148a returned 213 exact reads and 13 HTTP 503 out of 226 attempts (5.75%, 24.279 s recovery, 166.1 ms successful p95). Baseline was 308 requests with no failures. Both brokers were restored. Non-owner and anonymous checks returned 403 and 401.
- NO-GO for live Reports migration and definitive API Gateway routing. Both directions exceeded the 1 percent and 10 second gates. The retry on a fresh connection still uses the same NLB, which can select the stopped target until health converges. Retain verified mTLS and investigate bounded survivor selection and application-level broker readiness before repeating only the failed HA gate.
- Starting reviewed cleanup of the workload and foundation states in their dedicated temporary directories. Do not run these destroy plans against the canonical stack.

- Post-failover storage checks on disposable resources found one S3 image, one Reports row, one report_images row and one outbox row from the single setup write. No extra object was created by the authenticated read and retry traffic. The authorization probe passed.
- QA remained operational with Identity 1 desired/1 running, RDS available, discovery and public Reports HTTP 200, and the existing Gateway public HTTP 200 and protected anonymous HTTP 401.
- The canonical plan was not clean. It showed only replacement of the parked aws_ecs_task_definition.identity_pilot[0] and an update of the corresponding aws_ecs_service.identity_pilot[0] task-definition reference (1 add, 1 update, 1 destroy). It did not propose modifying the active Identity service or any live Reports, RDS or routing resource. Leave the parked-pilot refresh unapplied and resolve that state/configuration difference separately.
- The refreshed HM-37 manifest contains 119 deliverable files, grouped into review blocks of 49, 19 and 51. No local secret material or temporary plans belong in those reviews.

### CSR pilot cleanup and QA Academy restart

- Cleanup completed: 20 workload resources and 20 foundation resources removed, with both temporary Terraform states empty. Seven synthetic parameters and the synthetic bucket were removed.
- The Academy restart replaced the QA application EC2 host with i-0e48b166a4b72da2e. The embedded identity-fence installer had CRLF line endings and cloud-init stopped before starting Docker. Normalized the installer during Terraform packaging and resumed the current host bootstrap from the same Launch Template payload with LF normalization. Identity stayed delegated to ECS and the EC2 fence socket was active.
- Reports recovered on EC2 at its expected immutable digest, with RDS verify-full and canonical HTTPS JWKS. Terraform applied only two in-place updates for the compute Launch Template and ASG reference. No application instance replacement was triggered by the plan.
- The Reports migration decision remains NO-GO. Same-task CSR passed, but the authenticated AWS failover exceeded both the error and recovery thresholds in each direction. No real Reports or API Gateway cutover was attempted.

- Follow-up: the ASG replaced the first host after an ELB health-check failure, before the corrected template was promoted. The second host i-03adccb449f750b43 also originally launched with v8. Replayed the corrected bootstrap on that host and verified Docker and the Identity fence active, Reports alone running with the existing pinned digest, RDS verify-full and canonical JWKS, local health 200, and HTTP 200 on the public Reports site and existing Gateway. Verified the bootstrap installer in Launch Template v9 contains LF only. The ASG now references v9 for replacements.

### Targeted Reports failover remediation

- Reviewed a fresh isolated foundation plan: 20 additions and zero updates or deletions. The test retains the same NLB topology and tests 5-second active checks with unhealthy threshold two. Existing QA services are excluded. State and apply log are in %TEMP%/hm36-ha-plan.

- Targeted failover workload reviewed with 20 isolated additions. Reports uses the updated image and one task without an application AWS role. The CSR acceptance test is intentionally omitted.

- AWS initially rejected CreateTargetGroup HTTP 400 with "Health check interval must be greater than the timeout." The TCP default timeout was too high for a 5-second interval. The recovery plan added only the four missing load-balancer resources after setting a 2-second timeout. AWS reports TCP interval 5 s, timeout 2 s, unhealthy count 2, cross-zone enabled, unhealthy-connection termination enabled and ordinary deregistration delay 300 s. Fault injection stops the broker process without deregistering it, so ordinary planned deregistration is outside this measurement.
- Reports now retries only reads, with up to six attempts under an 8.5-second budget and small jitter, opening a fresh connection after a transient failure. Invalid TLS and authorization are not retried. Three local adapter tests passed. The synthetic image read is the separate application-readiness witness; the NLB checking port still uses TCP because it cannot present the Reports mTLS client identity.
- Active test sessions: workload apply and the correlated fault runner. The runner writes tuned-acceptance.log, tuned-target-health.log, tuned-phases.json and tuned-app-events.json under %TEMP%/hm36-ha-plan. If interrupted, restore both temporary broker services before any follow-up and preserve the two separate Terraform states for cleanup.

### Tuned failover acceptance passed in AWS

- Tested the same redundant two-node NLB design with TCP interval 5 s, timeout 2 s, unhealthy threshold two and cross-zone routing enabled. The earlier rejected create used the inherited timeout and was corrected without changing live QA. The Reports image used a bounded 8.5 s GET retry budget. All 104 local Maven tests passed.
- Baseline 306 authenticated reads, zero failures. Stop of i-0b3083308e0b2d505: 238/238 exact HTTP 200, first successful sampled read at 0.115 s, first failed target health sample at 12.351 s. Stop of i-074fe354f501ec9d2: 225/225 exact HTTP 200, first successful sampled read at 0.055 s, first failed target health sample at 12.666 s. Neither direction produced a client-visible failure. Application logs recorded 25 recoveries, 19 on attempt two, five on attempt three and one on attempt four. The NLB still reported the stopped targets healthy early in each fault and the GET retry masked that transition. No planned target deregistration was used.
- Anonymous access returned 401 and non-owner access returned 403. The single initial write left exactly one report, one report image, one outbox row and one S3 object. No write retry was exercised, and the read fault campaign produced no additional writes. Same-task CSR and Identity were not retested.
- Live Reports cutover not started. The promoted broker and credential worker still reject the real QA bucket by design, the existing canonical Reports ECS resource uses an isolated local storage sidecar, and the EC2 writer fence only applies to Identity. Applying the pilot with real QA credentials or routing would either fail closed on bucket validation or leave the EC2 Reports writer eligible to start after a replacement. Keep the live gateway integration intact until the exact QA bucket and Reports-specific writer interlock are implemented in a reviewed canonical cutover plan.
- Cleanup starts with the isolated workload then deletes the synthetic bucket/parameters and the isolated foundation. Assess the state in %TEMP% only.

- Live cutover schema witness ran in the current Reports container against its existing RDS verified-TLS configuration, read-only. QA_FLYWAY_VERSIONS=1,2,3 and QA_REPORTS_BREED_COLUMN=false. The tested Fargate digest sha256:0105fdb40f8ef780cf796866fdba4aec4cdbc5ac8dc89c30f6669f942c2e23e0 selects reports.breed in its ordinary list query. Routing real requests to that digest would fail even with Flyway disabled. No QA migration or write was performed.
- Use a V3-compatible build from the active Reports release, carrying only the broker adapter, same-task CSR and tested GET failover correction. The active release source df6182fed0f7 is available locally. Verify against the existing V3 schema and persistent image keys with Flyway and publishers disabled. Include the exact real QA bucket/prefix in the reviewed broker policy and fence Reports on EC2 durably before enabling a live ECS writer. These are prerequisites for a live route change, distinct from the now-passed HA gate.

- Cleanup verified: 20 workload plus 20 foundation resources removed, both temporary Terraform states empty, seven named synthetic parameters deleted and the synthetic bucket removed. The protected QA endpoints returned discovery 200, Reports listing 200, and existing Gateway public 200 and protected anonymous 401. The canonical plan still reports the old parked Identity pilot definition replacement and related service revision only. It was left unapplied.
