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
4. Production Promotion Gates reads the exact sealed attempt. The four increment gates still use the increment merge tree. A clean live QA seal cannot be used by the existing legacy PROD deploy. That workflow intentionally stops until a protected clean PROD deployment adapter exists.

No live output, active release, infrastructure parameter, account target or secret has been changed by this implementation.
