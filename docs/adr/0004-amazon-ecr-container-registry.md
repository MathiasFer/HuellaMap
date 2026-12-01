# ADR 0004: Amazon ECR Container Registry

- Status: Accepted
- Date: 2026-11-29
- Ticket: HM-19
- Related: HM-15 (bootstrap and remote state), HM-16 (networking and
  security), HM-17 (application load balancer), HM-18 (independent QA and
  production environments), ADR 0001 (single codebase), ADR 0002 (public
  application load balancer), ADR 0003 (production account onboarding)

## Context

Three Sprint 1 microservices need private container image storage before any
compute exists:

- `identity-service`: customized Keycloak image.
- `reports-service`: Java 21, Spring Boot, PostgreSQL/PostGIS, Kafka and a
  transactional outbox.
- `search-service`: Java 21, Spring Boot, Elasticsearch and Kafka.

QA (account `485209667102`) and production (account `911352156609`) are
independent AWS Academy accounts with independent remote states, both fully
deployed and answering HTTP 200. AWS Academy restricts the lab identity: IAM
objects are controlled by the platform, enhanced scanning and customer
managed KMS keys cost money, and the VocLab policy documents attached to
`LabRole` cannot be read (`iam:GetPolicy` is explicitly denied). Images must
stay private, immutable, cheap to store, and promotable from QA to production
without rebuilding.

## Decision

1. **One reusable module, one codebase.**
   `modules/ecr` provisions repositories with `for_each` and is called once
   from `stacks/platform`, exactly like the networking, security and load
   balancer modules. QA and production run identical code and differ only by
   account, so each account receives its own independent registry.

2. **Repository naming.**
   Repositories are keyed by service name and created as
   `huellamap/identity-service`, `huellamap/reports-service` and
   `huellamap/search-service`. The namespace comes from `project_name`, so
   the module stays generic. A future `huellamap/gateway-service` repository
   is added by inserting one key; it is intentionally **not** created in
   HM-19.

3. **Private, immutable, encrypted.**
   Every repository stays private (ECR default, never made public), uses
   `image_tag_mutability = "IMMUTABLE"` so a pushed tag cannot be
   overwritten, uses `AES256` encryption at rest (no customer managed KMS
   key, no extra cost) and sets `force_delete = false` so a destroy refuses
   to delete a repository that still holds images.

4. **Vulnerability scanning.**
   Each repository enables repository level `scan_on_push`. The account wide
   registry configuration is additionally set to `BASIC` with one wildcard
   `SCAN_ON_PUSH` rule, the preferred registry level mechanism. Both
   accounts currently report `scanType: BASIC` with an empty rule list, so
   the wildcard rule is a pure addition that overwrites no unrelated
   setting. `ecr_enable_registry_scanning` (default `true`) turns the
   registry level resource off when a future change must keep custom rules
   or when IAM denies `ecr:PutRegistryScanningConfiguration`. Enhanced
   scanning is not enabled.

5. **Lifecycle policy controls storage cost.**
   Each repository gets a lifecycle policy with a single rule: images
   without any tag (digest only pushes, deleted tags) are expired when older
   than 14 days (`sinceImagePushed`). The window is configurable per
   environment (`ecr_untagged_expiration_days`) and per repository
   (`untagged_expiration_days` override). Tagged release images are never
   expired automatically, because a tagged release may be deployed or
   required for a rollback.

6. **Exports for future compute and CI.**
   The stack exports `ecr_repository_names`, `ecr_repository_urls`,
   `ecr_repository_arns`, `ecr_registry_id` and `ecr_registry_url`. Future
   Launch Templates and Auto Scaling Groups consume the repository URLs for
   `docker pull`; GitHub Actions consumes them for `docker push`. No IAM
   object is created in HM-19.

7. **IAM reuses the existing lab roles.**
   `LabInstanceProfile` already points at `LabRole`, and `LabRole` in both
   accounts already has `AmazonEC2ContainerRegistryReadOnly` attached, so
   future EC2 instances can pull images without any new role or policy. The
   CI/CD publisher permissions are documented as a policy template in the
   Terraform README for a future GitHub Actions identity (OIDC role or
   scoped keys); nothing is created now. The VocLab policies attached to
   `LabRole` cannot be read, so their ECR statements stay unverified; the
   first apply of HM-19 is the practical permission test.

8. **Image tagging uses the Git commit SHA.**
   Every image is tagged with the full Git commit SHA of the build. The SHA
   tag is unique, immutable and traceable to the source revision. `latest`
   is never used as a deployment tag. Optional release tags of the form
   `vX.Y.Z` are allowed because they are immutable as well.

9. **Promotion reuses the artifact, never the build.**
   The pipeline builds and pushes the image once, into QA. Promotion pulls
   the image by digest from the QA registry, pushes the identical manifest
   into the production registry and compares the `imageDigest` reported by
   `aws ecr describe-images` in both accounts. Equal digests prove that the
   production image is the exact QA artifact. The accounts have separate
   registries, so the transfer travels through the workstation or a future
   CI job; server side cross-account replication is deliberately not used.

## Consequences

- Each environment pays for its own registry storage. ECR charges list price
  US$0.10 per GB per month in `us-east-1`; three repositories with one or
  two image versions each stay below roughly 5 GB per environment, so each
  registry costs under about US$0.50 per month (about US$1 for both) with
  the 14 day untagged rule bounding growth. Pushes are free, pulls from ECR
  to EC2 inside the region are free, and only pulls over the public internet
  incur data transfer charges.
- The first `apply` proves whether the VocLab policies allow
  `ecr:CreateRepository`, `ecr:PutLifecyclePolicy` and
  `ecr:PutRegistryScanningConfiguration`. If only the last one is denied,
  set `ecr_enable_registry_scanning = false`; repository level
  `scan_on_push` still applies.
- Repository names are namespace shaped (`huellamap/<service>`), so the
  future gateway repository reuses the same pattern without renaming
  anything.
- Immutable tags mean a tag can never be overwritten; rebuilding the same
  commit produces a new digest only when the build is not reproducible, so
  promotion must always compare digests instead of tags.
