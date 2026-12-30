# Deliver to clean QA

Wait until the bootstrap owner confirms the new account is ready. Do not run the historical platform workflows against clean resources. The account number, public hostname and clean-platform selection belong in the reviewed QA entry of infrastructure/terraform/environments/targets.json. This PR selects the clean QA target in Git. Workflow activation and repository settings remain owner operations.

QA is destroyed between sessions ([ephemeral-qa.md](ephemeral-qa.md)). Validation, plan and apply stop while it is down, while somebody is changing it, or when the recorded Academy session has no time for the deployment and a later teardown. Staging with `stage_only` still works.

## Bootstrap handoff

- Confirm the bootstrap backend bucket and key match clean_account.py, the private origin and public ALB have verified HTTPS, and all five ECS services have healthy tasks. Obtain the actual bucket, task and route mappings from the bootstrap owner.
- Set the output of `python scripts/clean_account.py inputs --environment qa --account <number>` as QA_CLEAN_TFVARS_JSON in both qa and qa-terraform-apply. The workflow checks the expected account, host, project and region and binds the canonical JSON hash to the staged manifest. Both environments must provide the same values.
- Set QA_ECS_BINDINGS in both environments to the actual cluster, service and container for identity-service, reports-service, search-service, analytics-service and web. A release with the nine services (HM-58) also needs the five entries below. Use QA-only credentials with read access to ECS, ECR, ELB and API Gateway for verification. Staging also requires ECR upload permissions. Keep the Terraform apply environment's owner approval, QA-only branch policy, disabled admin bypass and existing GPG plan keys.
- Supply the authorized disposable QA E2E accounts. Full consumer propagation and n8n are separate live scopes and remain unverified unless exercised. Do not enable the real outbox for a release just to satisfy the pipeline.

## Bindings of the new services

The cluster is `huellamap-qa-reports` for all of them. These are names, not secrets.

| Manifest name | Service | Container |
|---|---|---|
| map-service | huellamap-qa-map | map |
| organization-service | huellamap-qa-organization | organization |
| enrichment-service | huellamap-qa-enrichment | api |
| deduplication-service | huellamap-qa-deduplication | api |
| scraper-service | huellamap-qa-scraper (task definition: it has no ECS service) | collect |

## Manual release and rollback

1. Complete the four QA Candidate gates. Merge through the reviewed QA cutover process, then dispatch Deploy QA on qa with stage_only enabled. Imports use the approved archives, not service rebuilds. The web wrapper is built only if its content-keyed image is missing. Existing web images are checked against the tested files and proxy template. Record the staged run ID, attempt and release.json SHA-256.
2. Dispatch QA ECS Terraform release with those values. The saved plan uses the clean backend and immutable digest map. A no-op omits approval. Revision changes require the protected apply. Reports changes retain the controlled migration or rollback schema gate. Use the bootstrap procedure for foundational changes.
3. Dispatch Deploy QA on the same reviewed SHA with stage_only disabled. It refuses to publish missing images, verifies both serving snapshots, runs the live gates and then seals the exact attempt. The clean path does not invoke EC2 deploy or automatic EC2 rollback. Use protected Rollback for an earlier clean release with the same reviewed Terraform configuration. An initial validation with no previous clean release has no rollback candidate.
4. Production Promotion Gates reads the exact sealed attempt. The four increment gates still use the increment merge tree. A clean live QA seal can be promoted by the protected clean adapter only when the final approved qa-to-prod merge has the exact sealed tree. A partial increment still verifies its own merge-tree gates and cannot deploy.

This change leaves the active release and live infrastructure untouched.

## Clean PROD prerequisites

Configure the reviewed PROD target after its clean bootstrap, with an independent locked backend, all five deployed service bindings and the approved scoped credentials. Keep the QA promotion credentials read-only. Protect prod and prod-terraform-apply for the exact prod branch with an independent reviewer, self-review prevention and administrator bypass disabled. Set PROD_CLEAN_TFVARS_JSON to the same reviewed non-secret input map in both environments, without release_images. Supply PROD_ECS_BINDINGS in both environments. Set PROD_TERRAFORM_PLAN_PUBLIC_KEY and PROD_TERRAFORM_PLAN_FINGERPRINT in prod, and PROD_TERRAFORM_PLAN_PRIVATE_KEY and the three PROD_TF_APPLY AWS credential secrets in prod-terraform-apply.

Dispatch Deploy Production on the approved full merge with the exact sealed QA release ID. It exports the original OCI descriptors and blobs under QA read credentials, then imports and verifies the identical ECR digests under PROD credentials. Changed revisions pass through the shared encrypted plan and protected apply. With no changes, the plan skips apply and serving verification still runs. After a successful deployment, the active PROD record retains the QA seal checksum and the observed runtime fingerprint. To roll back, dispatch Rollback from prod and select the recorded previous release. It requires the same reviewed environment inputs and protects Reports schema changes with the existing explicit recovery approval.

Live IAM, registry support for preserving all OCI descriptors, backend values, approved environment settings and the clean PROD topology are prerequisites. The local tests do not validate these live inputs. Foundational creation remains the clean bootstrap owner's responsibility.

## Clean QA bootstrap handoff

Claude's handoff records account 612504579039, region us-east-1, the canonical host qa.huellamap.dynv6.net and issuer https://qa.huellamap.dynv6.net/auth/realms/huellamap. The backend uses bucket huellamap-tfstate-612504579039-us-east-1, key clean-platform/qa.tfstate, encryption and locking. The public ALB is huellamap-qa-alb-334226603.us-east-1.elb.amazonaws.com and Reports API is https://w2zx71dyu8.execute-api.us-east-1.amazonaws.com/pilot. PR #166 includes the broker correction. Infrastructure health is reported by the bootstrap owner.

| Component | Cluster | Service | Container |
| --- | --- | --- | --- |
| identity-service | huellamap-qa-identity-fargate | huellamap-qa-identity | identity |
| web | huellamap-qa-identity-fargate | huellamap-qa-web | web |
| reports-service | huellamap-qa-reports | reports | reports |
| search-service | huellamap-qa-reports | huellamap-qa-search | search |
| analytics-service | huellamap-qa-reports | huellamap-qa-analytics | analytics |

Generate the protected input map with the `inputs` command, which leaves out the images. Verify its host and ACM ARN against the target before setting the same JSON in both QA environments. Keep the original progress off GitHub. Preserve the actual AMI, route settings and event flags. The handoff records AMI ami-077b05da33b42e8ba, outbox and both projection consumers enabled, and no Groq. The Markdown summary alone cannot recover the exact input map.

The handoff records source 0244e4e03683bcbd40a6f2a7641b991ea15de4fb and six immutable ECR digests including the Reports certificate renewer sidecar. [QA Candidate run 49390469323, attempt 1](https://github.com/MathiasFer/HuellaMap/actions/runs/49390469323) passed Unit, Functional, Load and E2E for that source. The handoff lacks the candidate.json SHA-256, web bundle checksum and live QA seal binding the deployed digests to that attempt. Obtain the original records if available. Otherwise stage the next approved candidate and complete live verification and finalization before recording an active release or proposing PROD promotion.

Keep the currently disabled workflows disabled until the owner reviews the protected settings. In `qa`, configure QA-only AWS credentials, the plan public key and expected fingerprint, the five bindings above, the Terraform inputs, and disposable E2E accounts. In `qa-terraform-apply`, configure the dedicated apply credentials and private plan key, and the identical bindings and inputs. Restrict both to the reviewed QA workflow and branch. Apply requires MathiasFer as manual reviewer, with self-review prevention disabled for the single maintainer and administrator bypass disabled.
