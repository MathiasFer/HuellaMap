# Deliver to clean QA

Wait until the bootstrap owner confirms the new account is ready. Do not run the historical platform workflows against clean resources. The account number, public hostname and clean-platform selection belong in the reviewed QA entry of infrastructure/terraform/environments/targets.json. This change intentionally leaves that file and repository settings untouched.

## Bootstrap handoff

- Confirm the bootstrap backend bucket and key match clean_account.py, the private origin and public ALB have verified HTTPS, and all five ECS services have healthy tasks. Obtain the actual bucket, task and route mappings from the bootstrap owner.
- Export clean_account.variables for the running stage from the approved bootstrap inputs. Remove release_images and any sensitive material, keep the reviewed runtime configuration intact, and set the JSON as QA_CLEAN_TFVARS_JSON in both qa and qa-terraform-apply. The workflow checks the expected account, host, project and region and binds the canonical JSON hash to the staged manifest. Both environments must provide the same values.
- Set QA_ECS_BINDINGS in both environments to the actual cluster, service and container for identity-service, reports-service, search-service, analytics-service and web. Use QA-only credentials with read access to ECS, ECR, ELB and API Gateway for verification. Staging also requires ECR upload permissions. Keep the Terraform apply environment's owner approval, QA-only branch policy, disabled admin bypass and existing GPG plan keys.
- Supply the authorized disposable QA E2E accounts. Full consumer propagation and n8n are separate live scopes and remain unverified unless exercised. Do not enable the real outbox for a release just to satisfy the pipeline.

## Manual release and rollback

1. Complete the four QA Candidate gates. Merge through the reviewed QA cutover process, then dispatch Deploy QA on qa with stage_only enabled. Imports use the approved archives, not service rebuilds. The web wrapper is built only if its content-keyed image is missing. Existing web images are checked against the tested files and proxy template. Record the staged run ID, attempt and release.json SHA-256.
2. Dispatch QA ECS Terraform release with those values. The saved plan uses the clean backend and immutable digest map. A no-op omits approval. Revision changes require the protected apply. Reports changes retain the controlled migration or rollback schema gate. Use the bootstrap procedure for foundational changes.
3. Dispatch Deploy QA on the same reviewed SHA with stage_only disabled. It refuses to publish missing images, verifies both serving snapshots, runs the live gates and then seals the exact attempt. The clean path does not invoke EC2 deploy or automatic EC2 rollback. Use protected Rollback for an earlier clean release with the same reviewed Terraform configuration. An initial validation with no previous clean release has no rollback candidate.
4. Production Promotion Gates reads the exact sealed attempt. The four increment gates still use the increment merge tree. A clean live QA seal can be promoted by the protected clean adapter only when the final approved qa-to-prod merge has the exact sealed tree. A partial increment still verifies its own merge-tree gates and cannot deploy.

No live output, active release, infrastructure parameter, account target or secret has been changed by this implementation.

## Clean PROD prerequisites

Configure the reviewed PROD target after its clean bootstrap, with an independent locked backend, all five deployed service bindings and the approved scoped credentials. Keep the QA promotion credentials read-only. Protect prod and prod-terraform-apply for the exact prod branch with an independent reviewer, self-review prevention and administrator bypass disabled. Set PROD_CLEAN_TFVARS_JSON to the same reviewed non-secret input map in both environments, without release_images. Supply PROD_ECS_BINDINGS in both environments. Set PROD_TERRAFORM_PLAN_PUBLIC_KEY and PROD_TERRAFORM_PLAN_FINGERPRINT in prod, and PROD_TERRAFORM_PLAN_PRIVATE_KEY and the three PROD_TF_APPLY AWS credential secrets in prod-terraform-apply.

Dispatch Deploy Production on the approved full merge with the exact sealed QA release ID. It exports the original OCI descriptors and blobs under QA read credentials, then imports and verifies the identical ECR digests under PROD credentials. Changed revisions pass through the shared encrypted plan and protected apply. With no changes, the plan skips apply and serving verification still runs. After a successful deployment, the active PROD record retains the QA seal checksum and the observed runtime fingerprint. To roll back, dispatch Rollback from prod and select the recorded previous release. It requires the same reviewed environment inputs and protects Reports schema changes with the existing explicit recovery approval.

Live IAM, registry support for preserving all OCI descriptors, backend values, approved environment settings and the clean PROD topology are prerequisites. The local tests do not validate these live inputs. Foundational creation remains the clean bootstrap owner's responsibility.

## PR readiness and bootstrap handoff

The owner reports that account 612504579039 finished clean QA bootstrap, all five ECS services are running, and Terraform reports no changes. These are owner-reported results. The CD worktree has not queried AWS or received a sanitized output export. The reviewed targets.json still points QA at the historical account and stack, so the new delivery route remains inactive.

Claude should provide the following from the successful bootstrap run, without running a new plan for this handoff:

- Bootstrap Git SHA, confirmed canonical QA hostname and HTTPS issuer, state key and region, and the public ALB and private API endpoint identifiers.
- The running-stage Terraform input map with release_images removed and sensitive values excluded. Preserve the broker, RDS, route and event configuration. Secret references may be included, but not credentials, certificates with private keys, decrypted SSM values, raw Terraform state or saved plans.
- The actual ECS cluster, service, container and target groups for Identity, Reports, Search, Analytics and web, plus the immutable image digests. Include the web bundle checksum and QA Candidate run, attempt and candidate.json checksum if the bootstrap used a reviewed candidate archive.
- Existing no-change evidence and the serving readiness result. A successful bootstrap is infrastructure evidence. Release promotion still requires the exact candidate's Unit, Functional, Load and E2E evidence and a sealed QA deployment attempt.

Compare the export offline against deployment_target.py, clean-qa-delivery.py tf_inputs and the clean runtime bindings before changing the QA target. Confirm the running configuration and freeze the protected input map for the first release. The account-replacement bootstrap backend convention independently resolves to huellamap-tfstate-612504579039-us-east-1 with key clean-platform/qa.tfstate. Confirm these against the export. Production credentials and settings are separate.

The PR base is dev at 8ef655e. Use the existing maintenance/clean-platform-delivery branch and a policy-compatible title such as "ci: connect clean QA and protected PROD delivery". Keep target cutover and environment changes out of this PR until the owner approves them. The adapter suite previously passed 46 Python tests, promotion assertions and YAML/Bash syntax validation. No application or infrastructure code is changed by this PR.
