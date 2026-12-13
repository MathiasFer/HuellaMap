# HM-37 delivery inventory

Final HM-36 checkout snapshot on 2026-12-11 against the local origin/dev tracking ref.

- origin/dev: `191f845710396ed2d5c6b647224bbb2178bbf642`
- HEAD: `191f845710396ed2d5c6b647224bbb2178bbf642`
- Net delivery files: **130**.
- Tracked differences: 18. Untracked paths: 112.
- Committed: 0 paths. Staged: 0 paths. Unstaged: 18 paths.
- The inventory and handoff are included. Ignored local state, plans and credentials are outside the inventory.
- A path can have multiple Git layers. Net paths count once. Renames count as an old and a new path.

## Scope

| Area | Files |
| --- | ---: |
| Automation | 7 |
| CI/CD and testing | 17 |
| Documentation | 18 |
| Infrastructure and Terraform | 64 |
| Reports | 8 |
| Shared deployment tooling | 16 |

## Review order

1. **Infrastructure foundation (49 files).** Review AWS modules, state boundaries, QA routing, RDS, and the opt-in infrastructure. Validate formatting, plans and policy tests. Keep runtime activation disabled.
2. **Identity and RDS deployment tooling (19 files).** Based on PR 1. Verify same issuer, immutable digest, verified RDS TLS, session and proxy behavior, and service-specific rollback. Keep Identity validation independent of the Reports release.
3. **Reports, automation and release verification (62 files).** Based on PRs 1 and 2. Review optional storage wiring, expiry and HA tests, deployment selectors and CI independently of activation. Keep event publishing and automation delivery behind separate QA gates.

The roughly 70-file target is a review budget, not a minimum. Preserve the three boundaries even when each is smaller. For promotion, use immutable digests and a release manifest containing approved SHAs and environment-specific infrastructure settings. Cut short-lived release candidates from the approved integration state, promote to QA, then to an optional preproduction branch or environment using the same artifacts. Keep promotion PRs limited to version pins and environment deltas. Apply separate reviews for infrastructure and application traffic. Sync integration continuously and avoid long-lived aggregate promotion diffs.

## Delivery manifest

| Review | Area | Layers | Path |
| --- | --- | --- | --- |
| 1 | CI/CD and testing | Untracked | `tests/cicd/test-hm36-pilot-plan.py` |
| 1 | Documentation | Untracked | `docs/adr/0009-ecs-service-scaling-and-api-gateway.md` |
| 1 | Documentation | Untracked | `docs/adr/0010-amazon-rds-postgresql.md` |
| 1 | Documentation | Untracked | `docs/hm-36-qa-recovery.md` |
| 1 | Documentation | Untracked | `docs/hm-36-rds-gates-recovery.md` |
| 1 | Documentation | Untracked | `docs/hm-36-rds-qa-cutover.md` |
| 1 | Documentation | Untracked | `docs/hm-36-reports-http-api.md` |
| 1 | Documentation | Unstaged | `infrastructure/terraform/README.md` |
| 1 | Documentation | Untracked | `infrastructure/terraform/environments/qa/reports-ecs-autoscaling.md` |
| 1 | Documentation | Untracked | `infrastructure/terraform/environments/qa/reports-ecs-pilot.md` |
| 1 | Infrastructure and Terraform | Unstaged | `infrastructure/terraform/environments/qa/env.tfvars` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/environments/qa/identity-ecs-pilot.tfvars.example` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/environments/qa/reports-ecs-autoscaling.tfvars.example` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/environments/qa/reports-ecs-pilot.tfvars.example` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/environments/qa/reports-http-api.tfvars.example` |
| 1 | Infrastructure and Terraform | Unstaged | `infrastructure/terraform/modules/compute/main.tf` |
| 1 | Infrastructure and Terraform | Unstaged | `infrastructure/terraform/modules/compute/templates/user-data.sh.tftpl` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/postgres-rds/.terraform.lock.hcl` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/postgres-rds/main.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/postgres-rds/tests/safety.tftest.hcl` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/postgres-rds/variables.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/postgres-rds/versions.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/.terraform.lock.hcl` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/autoscaling.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/main.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/network.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/outputs.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/synthetic-cpu-load.sh.tftpl` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/synthetic-health.sh` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/tests/pilot.tftest.hcl` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/variables.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-http-api/.terraform.lock.hcl` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-http-api/main.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-http-api/origin.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-http-api/tests/pilot.tftest.hcl` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-http-api/variables.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/pilots/fargate-acceptance-foundation/broker-ha.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/pilots/fargate-acceptance-foundation/certificate-delivery.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/pilots/fargate-acceptance-foundation/main.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/pilots/identity-storage-acceptance/main.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/pilots/reports-storage-gateway/main.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/stacks/platform/identity-ecs-pilot.tf` |
| 1 | Infrastructure and Terraform | Unstaged | `infrastructure/terraform/stacks/platform/main.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/stacks/platform/pilot-oidc-network.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/stacks/platform/postgres-rds.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/stacks/platform/rds-pilot-runtime.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/stacks/platform/reports-ecs.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/stacks/platform/reports-http-api.tf` |
| 1 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/stacks/platform/reports-real-pilot.tf` |
| 2 | CI/CD and testing | Untracked | `tests/cicd/test-rds-activation-publisher.py` |
| 2 | CI/CD and testing | Untracked | `tests/cicd/test-rds-activation.sh` |
| 2 | CI/CD and testing | Untracked | `tests/cicd/test-rds-gate1-recovery.py` |
| 2 | CI/CD and testing | Unstaged | `tests/identity/test_oidc_integration.py` |
| 2 | CI/CD and testing | Untracked | `tests/poc/hm36-s3-broker/keycloak_acceptance.py` |
| 2 | Documentation | Untracked | `docs/hm-36-identity-fargate-pilot.md` |
| 2 | Documentation | Untracked | `docs/hm-36-independent-delivery.md` |
| 2 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/stacks/platform/identity-qa-ecs.tf` |
| 2 | Shared deployment tooling | Untracked | `scripts/activate-rds-ec2-runtime.py` |
| 2 | Shared deployment tooling | Untracked | `scripts/check-rds-restored-apps.py` |
| 2 | Shared deployment tooling | Untracked | `scripts/e2e-rds-authenticated.py` |
| 2 | Shared deployment tooling | Untracked | `scripts/install-qa-identity-fence.sh` |
| 2 | Shared deployment tooling | Untracked | `scripts/provision-ecs-pilot-secrets.py` |
| 2 | Shared deployment tooling | Untracked | `scripts/provision-rds-databases.py` |
| 2 | Shared deployment tooling | Untracked | `scripts/reconcile-qa-keycloak-policy.py` |
| 2 | Shared deployment tooling | Untracked | `scripts/rehearse-rds-migration.py` |
| 2 | Shared deployment tooling | Untracked | `scripts/run-rds-rehearsal-gate1.py` |
| 2 | Shared deployment tooling | Untracked | `scripts/stage-rds-ec2-runtime.py` |
| 2 | Shared deployment tooling | Untracked | `scripts/test-rds-snapshot-restore.ps1` |
| 3 | Automation | Untracked | `automation/n8n/compose.yaml` |
| 3 | Automation | Untracked | `automation/n8n/environments/prod.env` |
| 3 | Automation | Untracked | `automation/n8n/environments/qa.env` |
| 3 | Automation | Untracked | `scripts/deploy-n8n.sh` |
| 3 | Automation | Untracked | `scripts/n8n-proxy-qa.sh` |
| 3 | Automation | Untracked | `scripts/n8n-remote.sh` |
| 3 | Automation | Untracked | `scripts/provision-n8n-secrets.ps1` |
| 3 | CI/CD and testing | Unstaged | `.github/workflows/ci.yml` |
| 3 | CI/CD and testing | Unstaged | `tests/cicd/run-tests.sh` |
| 3 | CI/CD and testing | Unstaged | `tests/cicd/test-deploy-services.sh` |
| 3 | CI/CD and testing | Untracked | `tests/cicd/test-n8n-deploy.sh` |
| 3 | CI/CD and testing | Unstaged | `tests/e2e/test_reports_api_e2e.py` |
| 3 | CI/CD and testing | Untracked | `tests/poc/hm36-s3-broker/StoragePortProbe.java` |
| 3 | CI/CD and testing | Untracked | `tests/poc/hm36-s3-broker/broker.py` |
| 3 | CI/CD and testing | Untracked | `tests/poc/hm36-s3-broker/fargate_acceptance.py` |
| 3 | CI/CD and testing | Untracked | `tests/poc/hm36-s3-broker/ha_acceptance.py` |
| 3 | CI/CD and testing | Untracked | `tests/poc/hm36-s3-broker/test_client_certificate.py` |
| 3 | CI/CD and testing | Untracked | `tests/poc/hm36-s3-broker/test_csr_mtls.py` |
| 3 | Documentation | Untracked | `docs/hm-36-private-n8n-qa.md` |
| 3 | Documentation | Untracked | `docs/hm-36-real-ecs-acceptance.md` |
| 3 | Documentation | Untracked | `docs/hm-36-real-fargate-services.md` |
| 3 | Documentation | Untracked | `docs/hm-36-s3-fargate-access.md` |
| 3 | Documentation | Untracked | `docs/hm-36-sprint-2-handoff.md` |
| 3 | Documentation | Untracked | `docs/hm-37-delivery-inventory.md` |
| 3 | Documentation | Unstaged | `docs/n8n-aws-deployment.md` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/client_certificate.py` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/credential_agent.py` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/hm36-storage-broker.service` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/hm36-storage-credentials.service` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/hm36-storage-issuer.service` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/publish-pilot-client-identity.sh` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/renew_task_identity.py` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/renewal.Dockerfile` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/renewal_client.py` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/renewal_issuer.py` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/server.py` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/storage_scope.py` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/storage-broker/verify_boundary.py` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/intermediary-routing.tf` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/intermediary.tf` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/launch-intermediary.sh` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/modules/reports-ecs/launch-renewer.sh` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/pilots/reports-storage/.terraform.lock.hcl` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/pilots/reports-storage/alb.tf` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/pilots/reports-storage/autoscaling.tf` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/pilots/reports-storage/main.tf` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/pilots/reports-storage/tests/isolation.tftest.hcl` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/stacks/platform/reports-qa-broker.tf` |
| 3 | Infrastructure and Terraform | Untracked | `infrastructure/terraform/stacks/platform/reports-qa-ecs.tf` |
| 3 | Reports | Unstaged | `services/reports-service/src/main/java/org/huellamap/reports/api/ApiExceptionHandler.java` |
| 3 | Reports | Untracked | `services/reports-service/src/main/java/org/huellamap/reports/application/port/StorageUnavailableException.java` |
| 3 | Reports | Untracked | `services/reports-service/src/main/java/org/huellamap/reports/config/BrokerStorageConfig.java` |
| 3 | Reports | Unstaged | `services/reports-service/src/main/java/org/huellamap/reports/config/StorageConfig.java` |
| 3 | Reports | Untracked | `services/reports-service/src/main/java/org/huellamap/reports/infrastructure/BrokerObjectStorage.java` |
| 3 | Reports | Unstaged | `services/reports-service/src/main/java/org/huellamap/reports/infrastructure/S3ObjectStorage.java` |
| 3 | Reports | Unstaged | `services/reports-service/src/main/resources/application.yml` |
| 3 | Reports | Untracked | `services/reports-service/src/test/java/org/huellamap/reports/infrastructure/BrokerObjectStorageTest.java` |
| 3 | Shared deployment tooling | Unstaged | `scripts/deploy-services.sh` |
| 3 | Shared deployment tooling | Unstaged | `scripts/lib/release.sh` |
| 3 | Shared deployment tooling | Untracked | `scripts/provision-qa-reports-broker.py` |
| 3 | Shared deployment tooling | Untracked | `scripts/stage-reports-v3-broker.py` |
| 3 | Shared deployment tooling | Unstaged | `scripts/verify-deployment.sh` |
