# Proposed private n8n deployment for QA and Production

Status: design proposal for HM-34. No AWS resource, Terraform module, security group, IAM policy,
or GitHub Actions workflow is changed by this task.

This proposal keeps the HM-34 local integration intact: Reports publishes report events through the
PostgreSQL transactional outbox and Kafka, then forwards a sanitized, authenticated event to the n8n
production webhook. n8n remains an asynchronous consumer and is never in the report creation path.

## Placement

n8n runs as one Docker Compose service on the existing persistent data EC2 instance described in
ADR 0008. It never runs on the application Auto Scaling group because application instances are
ephemeral and multiple instances would create duplicate workflow runners. The data host already
owns durable EBS storage, PostgreSQL, Kafka, Elasticsearch, and a bounded memory budget.

- Container state: dedicated EBS-backed directory `/mnt/huellamap-data/n8n`, mounted at
  `/home/node/.n8n`. It holds the workflow database, encrypted credentials, the local
  deduplication state file, and the pinned workflow import.
- Encrypted at rest: the existing encrypted EBS data volume. Snapshot policy must cover the n8n
  directory together with PostgreSQL and Kafka.
- Image: pin `n8nio/n8n` by digest in the deployment manifest, not a floating tag.
- Database: start with the embedded SQLite database on the data volume, as allowed by ADR 0008.
  A later migration to a dedicated `huellamap_n8n` PostgreSQL database is a separate change.

## Network design

```text
Internet
   |  (no inbound 5678 or 5680)
   X
Application ASG instances (Reports producers/consumers)
   |  HTTPS 8443, only from the application security group
   v
Data host internal reverse proxy (TLS, /webhook/ only)
   |  loopback HTTP 5678
   v
n8n container (editor + webhook, 127.0.0.1:5678 on the data host)

Administrator workstation
   |  AWS SSM Session Manager port forwarding
   v
SSM agent on the data host -> 127.0.0.1:5678 (editor)
```

Rules:

1. **No public inbound port 5678 or 5680.** The data host has no security-group ingress rule for
   either port. n8n binds the container port to `127.0.0.1:5678` on the data host.
2. **No public ALB route to the editor.** The application ALB, target groups, and Nginx
   configuration must not contain a listener or path rule for n8n's editor or webhook port. The
   editor is not an application route.
3. **Internal authenticated webhook.** A small reverse proxy on the data host listens on the
   private IP on `8443` with TLS and forwards only `/webhook/` to `127.0.0.1:5678`. The data
   security group allows `8443` only from the application security group. Editor paths are not
   proxied. Since HM-43 Reports sends a short-lived HS256 bearer token in `Authorization` and the
   `Idempotency-Key`; the n8n `jwtAuth` credential verifies the token before any execution. The
   proxy must reject every path other than `/webhook/` and must forward `Authorization` unchanged
   (the HM-36 nginx configuration does).
4. **Encrypted transport.** Use an internal certificate from ACM Private CA, a private CA managed
   outside the application, or a pinned internal certificate. Publish a private Route 53 name such
   as `automation.<env>.internal.huellamap` so Reports uses
   `https://automation.<env>.internal.huellamap/webhook/huellamap-report`. Reports refuses plain
   HTTP outside loopback or the explicit local Compose opt-in. Keep Kafka and PostgreSQL on the
   private data network; do not expose them through the proxy.
5. **Administrative access through SSM.** The preferred editor path is AWS Systems Manager Session
   Manager port forwarding from an authorized administrator workstation to the data host, for
   example a local `127.0.0.1:5680` forwarding to the data host's `127.0.0.1:5678`. This requires
   the AWS Academy account to permit SSM Session Manager, the instance profile to include the
   required `ssm` and `ssmmessages` permissions, and the SSM agent to be installed and healthy.
   No inbound security-group rule is needed for this path. If an Academy policy blocks Session
   Manager, a future bastion host is the optional alternative: a small private subnet host reached
   through SSM or an administrator-IP-restricted SSH rule, with a local port forward to the data
   host's loopback editor port. A bastion must not expose n8n directly to the internet.
6. **Native editor authentication.** Keep n8n user management enabled. Create the owner account
   interactively through the loopback or SSM-forwarded editor. Store the password in an approved
   password manager, not in the repository, Compose, Terraform, or GitHub.
7. **No duplicate execution from application autoscaling.** n8n is a single non-ASG service.
   Reports may scale, but all Report instances share the Kafka consumer group
   `reports-n8n-adapter` with one partition, so one consumer is active at a time. Outbox claims use
   PostgreSQL `SKIP LOCKED`. Rebalances can redeliver events; n8n deduplicates by stable `eventId`.
   Do not run n8n in queue mode with multiple workers until a shared database, Redis, and a
   deliberate concurrency design exist.

## Secrets and lifecycle

Use an automation-only SSM prefix, for example `/huellamap/<env>/automation/`:

| Name | Purpose |
|---|---|
| `N8N_ENCRYPTION_KEY` | Encrypts stored n8n credentials. Must be backed up with the n8n volume. |
| `N8N_WEBHOOK_SECRET` | HS256 key shared by the Reports signer and the n8n `jwtAuth` credential (HM-43). |
| TLS private key or certificate reference | Internal webhook transport. Keep out of application bundles. |

- The n8n deployment reads only the automation prefix. It must not receive the Identity, Reports
  database, S3, or Groq bundles. This also reduces the sibling-credential exposure noted in
  `docs/secrets-inventory.md`.
- Run n8n as its own Compose project on the data host with its own start, stop, upgrade, backup, and
  restore procedure. Do not tie its lifecycle to the application release manifest.
- Rotate `N8N_WEBHOOK_SECRET` in one coordinated step: update the SSM value, recreate the n8n
  container with the new credential import, update the Reports environment, and verify the new
  secret before retiring the old value. Rotating the encryption key requires exporting or migrating
  credentials first; never change it casually.
- Pin the image digest and record it in the deployment manifest. Upgrade deliberately, then rerun
  the workflow import and the authenticated webhook test.

## Application behavior during an n8n outage

- Report creation commits the outbox row and returns normally.
- The outbox publisher retries Kafka publication with its database lease.
- The consumer retries the webhook a bounded number of times, then stores the full event in
  PostgreSQL `failed_event`.
- Recovery retries stored events with capped backoff after n8n returns.
- No notification provider is called in HM-34, so there is no external side effect to duplicate or
  compensate.

## Operational checks

- Verify no security group or ALB rule publishes 5678 or 5680.
- Verify the proxy serves only `/webhook/` on the internal TLS endpoint.
- Verify unauthenticated webhook requests return HTTP 403.
- Verify the expected webhook response and deduplication after a synthetic report event. The private deployment does not save raw execution payloads that can contain the shared webhook header.
- Verify duplicate delivery returns the stored summary and does not repeat the branch effect.
- Verify `failed_event` drains after a controlled n8n outage.
- Verify the n8n volume and encryption key are included in backup/restore tests.
- Run the n8n security audit command supported by the pinned release before enabling production.

## HM-37 deployment interface

The versioned automation artifacts are compose.yaml, the environment files,
the workflow export and the host scripts. Use the same SSM entry point for
QA and PROD. Bind n8n to loopback and keep its data under the mounted
persistent volume. Routine deploys do not need an AWS Console or editor
session. The deployment verifies its AWS account, data host and exact
environment-specific automation SSM prefix before operating.

Validate offline from the repository root:

```powershell
node automation/n8n/validate-workflow.mjs
docker compose -f automation/n8n/compose.yaml config --quiet
& 'C:/Program Files/Git/bin/bash.exe' tests/cicd/test-n8n-deploy.sh
& 'C:/Program Files/Git/bin/bash.exe' scripts/deploy-n8n.sh --environment qa --mode all --dry-run
& 'C:/Program Files/Git/bin/bash.exe' scripts/deploy-n8n.sh --environment prod --mode all --dry-run
```

On a new environment, a maintainer provisions the two SecureStrings once.
If a volume or n8n installation already exists, recover the original
encryption key first. Never generate a replacement key for that volume.

```powershell
.\scripts\provision-n8n-secrets.ps1 -Environment qa -AwsProfile huellamap-qa -AutoGenerate
```

After approved provisioning and with environment-scoped AWS credentials
available to the runner, HM-37 should invoke:

```bash
# Initial deployment, or a change to Compose, runtime config, or image:
bash scripts/deploy-n8n.sh --environment qa --mode all
# Workflow artifact changed and the same runtime is already healthy:
bash scripts/deploy-n8n.sh --environment qa --mode import
# Post-deployment check:
bash scripts/deploy-n8n.sh --environment qa --mode verify
```

Use prod in place of qa with the protected PROD credentials and configuration.
PROD deployment requires a reviewed immutable n8n image digest. The QA config pins the selected tag by digest. The PROD example requires a reviewed digest before use. Selective CI/CD
should trigger workflow-only imports when the versioned n8n workflow changes
and use the full deployment mode when runtime or deployment files change.
Serialize deployment per environment. The host also takes a per-environment
lock. Workflow and credential hashes allow an unchanged import to skip the
container restart. Docker Compose can retain an unchanged container; a changed
workflow restarts the existing container to register the active webhook.

Complete the first owner account setup through the existing private access
procedure if it has not been done. Provision the internal HTTPS webhook
proxy and restricted security group before enabling Reports delivery.
The loopback Compose port cannot receive requests from the separate
application host and must stay private. The verify command checks local
health and rejects an unauthenticated webhook. Validate authenticated
delivery from Reports as the integration acceptance test. Existing
credentials and execution state must be backed up with the data volume.
