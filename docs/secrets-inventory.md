# HuellaMap secret and configuration inventory

## Audit scope and status

Audit date: 2026-12-07. Reviewed repository templates, Compose, Spring configuration, Terraform,
deployment scripts, and GitHub Actions definitions. Local checks inspected presence and effective
configuration without emitting values. GitHub checks listed secret names only. No AWS parameter
values or live infrastructure were accessed or changed.

- **Present** means the name appeared in GitHub metadata or a local setting was nonempty.
  It does not establish credential validity, expiry, access scope, or successful authentication.
- **Missing** means the expected local file or key was absent or empty in the observed configuration.
  An optional missing credential can be intentional.
- **Unverified** means the actual cloud setting, secret contents, or validity was not checked.
- **N/A** means the current deployment does not use that credential in that environment.

Root Compose reads the ignored .env. The standalone stacks use ignored
services/identity-service/.env and services/reports-service/.env, both absent at audit time.
The ignored frontend/.env.local contains VITE_OIDC_AUTHORITY and VITE_OIDC_CLIENT_ID.
Its settings enter the browser bundle and must be public. Checked-in .env.example files document
names and disposable development defaults. Never reuse these defaults for QA or PROD.

## Remote storage map

| Reference used below | QA | PROD | Type and status |
|---|---|---|---|
| Identity bundle | /huellamap/qa/app/secrets/identity-service | /huellamap/prod/app/secrets/identity-service | SSM SecureString env bundle. QA provisioner exists. PROD path follows the shared deploy convention. Both unverified. |
| Reports bundle | /huellamap/qa/app/secrets/reports-service | /huellamap/prod/app/secrets/reports-service | SSM SecureString env bundle. Reports provisioner is environment-aware. Both unverified. |
| Data prefix | /huellamap/qa/data | /huellamap/prod/data | SSM SecureString parameters appended to each prefix below. Both unverified. |
| Actions | GitHub environment qa | GitHub environment prod | QA secret names verified. The environment listing returned only qa and the prod secret request returned HTTP 404. PROD presence and access are unverified. |

The application deploy script writes SSM bundles to /opt/huellamap/app/.app-secrets.env with
mode 0600. Data bootstrapping writes /opt/huellamap/.env with mode 0600. These are runtime copies.
SSM is the configured source of truth. Use environment-scoped IAM and KMS access. Inspect
metadata with SSM DescribeParameters when authorized. Avoid dumping Docker configuration,
container environments, Terraform plans, bootstrap files, or resolved Compose to shared logs.

## Identity and PostgreSQL

| Name | Consumer and requirement | Local storage and status | QA storage and status | PROD storage and status | Configuration or rotation |
|---|---|---|---|---|---|
| KC_BOOTSTRAP_ADMIN_USERNAME, KC_BOOTSTRAP_ADMIN_PASSWORD | Initial Keycloak administration. Required for bootstrap access. | Root .env or Identity standalone .env. Effective root Compose values present via development defaults. | Identity bundle. Unverified. | Identity bundle. Unverified. | Use secure input in the environment-specific admin provisioning process. For an existing realm, rotate the real administrative account in Keycloak and verify access before retiring the previous credential. Editing bootstrap variables does not change existing users. |
| KC_DB_PASSWORD, KEYCLOAK_DB_PASSWORD | Same Keycloak PostgreSQL role password under app and data variable names. Required. | KC_DB_PASSWORD in root or Identity standalone .env; root default present. Identity Compose maps it to POSTGRES_PASSWORD. | Data prefix + /postgres/keycloak-password and Identity bundle KC_DB_PASSWORD. Unverified. | Same suffix and bundle field under PROD. Unverified. | Coordinate the PostgreSQL role update with both SSM representations and recreate the Identity app container. Existing database initialization is not rerun by changing the env file. |
| REPORTS_DB_PASSWORD | Reports JDBC and the Reports PostgreSQL role. Required. | Root .env or Reports standalone .env. Effective root default present and mapped to POSTGRES_PASSWORD for the local database. | Data prefix + /postgres/reports-password and Reports bundle. Unverified. | Same suffix and bundle field under PROD. Unverified. | Update the persistent PostgreSQL role and both SSM representations in one change window. Recreate Reports and verify its database connection. |
| POSTGRES_ADMIN_PASSWORD | Data-tier PostgreSQL administrator. Required for managed data bootstrap and administration. | Root stack uses separate development database credentials above. No separate POSTGRES_ADMIN_PASSWORD override observed. | Data prefix + /postgres/admin-password. Unverified. | Data prefix + /postgres/admin-password. Unverified. | Use the approved PostgreSQL administrator rotation procedure, keep the mounted data volume, and update SSM after coordinating the actual role change. |
| User passwords and private realm signing keys | Keycloak users and token signing. Required at runtime and managed by Keycloak. | Keycloak database/provider via the local volume. Individual credentials and key state unverified. | Persistent Keycloak database/provider. Unverified. | Persistent Keycloak database/provider. Unverified. | Use Keycloak account reset and signing-key lifecycle procedures. Preserve old verification keys through outstanding token lifetimes when rolling keys. Public JWKS and issuer URLs are configuration. |
| Google OAuth credential and SMTP authentication | Optional Keycloak features. | No wired credential names or active configuration in the repository. | Keycloak administration plus environment-specific approved secret storage if enabled. Unverified. | Same pattern. Unverified. | Configure only when enabled and tested. Keep credentials out of the realm import and frontend. The public web, Android and desktop OIDC clients have no embedded client secret. |

Public or operational configuration includes KC_DB, KC_DB_URL, KC_DB_USERNAME, KC_HOSTNAME,
KC_HOSTNAME_STRICT, KC_HTTP_RELATIVE_PATH, KC_HEALTH_ENABLED, IDENTITY_HOST_PORT,
LOCAL_IDENTITY_PORT and JAVA_OPTS_APPEND. PostgreSQL also consumes POSTGRES_DB, POSTGRES_USER,
KEYCLOAK_DB_NAME, KEYCLOAK_DB_USER, REPORTS_DB_NAME and REPORTS_DB_USER. The data platform declares
the admin user, database names and ports in its environment tfvars. Use each environment's
configured hostname, database and client redirect allowlist. The PROD runtime configuration
should be checked separately before promotion.

## Reports integrations

| Name | Consumer and requirement | Local storage and status | QA storage and status | PROD storage and status | Configuration or rotation |
|---|---|---|---|---|---|
| GROQ_API_KEY / LOCAL_GROQ_API_KEY | Reports Groq adapter. Required only when analysis is enabled. | Root .env has nonempty LOCAL_GROQ_ENABLED, LOCAL_GROQ_API_KEY and LOCAL_GROQ_MODEL. Effective Compose enables Groq, but the running Reports container still has it disabled and has no key. Credential validity unverified. Standalone uses GROQ_API_KEY. | Reports bundle GROQ_API_KEY. Unverified. | Reports bundle GROQ_API_KEY if enabled. Unverified. | Use a Groq credential scoped to the intended environment. Recreate Reports after updating local or SSM config. For rotation, verify a small approved inference with the replacement before revoking the old key. |
| AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY / LOCAL_S3_ACCESS_KEY, LOCAL_S3_SECRET_KEY / S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY | Local S3-compatible service and Reports SDK. Required as a matching pair for authenticated local object access. | Root aliases are mapped to AWS SDK env names in Reports, SeaweedFS and its bucket-init job. Effective disposable defaults present. Standalone Compose uses the S3 aliases with Moto. | Application uses AWS role credentials. No static S3 app key declared. Role access unverified. | Same instance-role mechanism. Unverified. | Change local client/server credentials together. In AWS use environment role and bucket policies scoped to the intended bucket and object prefix. Academy credentials used by deployment are a separate concern. |
| WEED_S3_SSE_KEK / LOCAL_S3_ENCRYPTION_KEY | SeaweedFS encryption key. Required for the local encrypted object store. | Root .env alias with an effective disposable Compose default present. | N/A. AWS S3 uses its configured server-side encryption policy. | N/A. AWS S3 policy unverified. | Keep the same local key while keeping the volume. Plan backup and object migration before a key change. Use the configured AWS S3 encryption policy for cloud storage. |
| GEOCODING_API_KEY | Reports Photon adapter. Optional for the public provider; required if a configured compatible provider requires X-Api-Key. | Missing from the running container. Spring accepts it. Supply it to the Reports container via a private Compose override or host process environment; a root .env entry alone is not forwarded by the existing Compose service. | Reports bundle if needed. No current provisioner mapping. Unverified. | Reports bundle if needed. Unverified. | Confirm the intended provider and header. Scope and replace the key server-side, verify address lookup, and revoke the old key. |
| N8N_ENCRYPTION_KEY | n8n credential encryption. Required only if the optional automation profile runs. | Root or Reports standalone .env. Empty or inactive in effective default Compose. | No n8n credential bundle is wired by the current app deployment. N/A for the default release. | Same. | Generate a strong random value before enabling the profile. Keep it with the protected backup of the n8n data volume. Plan credential export or supported migration before changing it. |
| N8N_WEBHOOK_SECRET | HS256 key: Reports signs each webhook token; n8n verifies it with the `huellamap-webhook-jwt` credential (HM-43). At least 32 characters. Required only when automation is enabled. | Root alias LOCAL_N8N_WEBHOOK_SECRET or Reports standalone .env. Missing or inactive by default. | Reports bundle only if automation is enabled; n8n credential imported from the same SSM parameter. Unverified. | Same conditional pattern. Unverified. | Follow the rotation steps of docs/n8n-automation-runbook.md: pause the adapter, rotate both ends, re-schedule 401/403 dead letters. |
| N8N_DB_ADMIN_PASSWORD, N8N_DB_PASSWORD, N8N_AUTOMATION_DB_PASSWORD | n8n PostgreSQL: bootstrap administrator, n8n application role, and the least-privilege `automation_workflow` role used by the workflow credential (HM-43). | Root or Reports standalone .env, automation profile only. Empty by default; n8n refuses to start without them. | Not provisioned. HM-37 must create the database, roles and SecureStrings. | Same. | Change the role password in PostgreSQL and re-import the `huellamap-automation-db` credential (automation role) or restart n8n (application role). |
| Kafka broker credentials | Reports producer and consumer. No Kafka authentication secret wired. | Compose uses PLAINTEXT on the configured internal broker listener. | Terraform data Compose uses PLAINTEXT within the data network. Live configuration unverified. | Same template. Live configuration unverified. | Restrict network reachability. Adding SASL or TLS would require a coordinated broker and client change. |
| ELASTIC_PASSWORD, SEARCH_PASSWORD | Elasticsearch administrator and restricted search user. Required by the shared data bootstrap. | Root search is optional and has no analogous local remote-data credential mapping. | Data prefix + /elasticsearch/password and /elasticsearch/search-password. Unverified. | Same two suffixes under PROD. Unverified. | Rotate the corresponding Elasticsearch users first in a coordinated change, update the data parameters, and verify applications using the restricted account. |

Additional runtime configuration by consumer:

- **Reports and OIDC:** PORT, LOCAL_REPORTS_PORT, REPORTS_DB_URL, REPORTS_DB_USER, DB_POOL_SIZE,
  OIDC_ISSUER_URI, OIDC_JWKS_URI, OIDC_AUDIENCE, REPORT_DEFAULT_EXPIRATION_DAYS, JAVA_TOOL_OPTIONS.
  Reports bundle provisioning supplies DB URL/user and OIDC settings, and remaining tunables
  use Spring defaults unless overridden.
- **S3:** REPORTS_S3_BUCKET, AWS_REGION, AWS_DEFAULT_REGION, S3_ENDPOINT, S3_SIGNING_ENDPOINT and
  LOCAL_S3_PORT. Use the configured regional endpoint in AWS and the loopback signing endpoint
  for the local browser. Cloud S3 uses an instance role; signing needs the scoped GetObject
  permission. Bucket location, encryption and access-policy runtime state are unverified.
- **Groq:** GROQ_ENABLED, GROQ_MODEL, GROQ_MAX_REQUESTS_PER_HOUR, LOCAL_GROQ_ENABLED and
  LOCAL_GROQ_MODEL. Optional tuning names are GROQ_CONNECT_TIMEOUT, GROQ_ATTEMPT_TIMEOUT,
  GROQ_TOTAL_TIMEOUT, GROQ_MAX_ATTEMPTS, GROQ_RETRY_DELAY, GROQ_CONCURRENCY, GROQ_WINDOW_SIZE,
  GROQ_MINIMUM_CALLS, GROQ_FAILURE_THRESHOLD, GROQ_OPEN_DURATION and GROQ_HALF_OPEN_CALLS.
  Configure cloud overrides through the Reports bundle. Check Compose status without printing its
  resolved values. Recreate the local Reports container to apply an edited .env.
- **Kafka:** KAFKA_BOOTSTRAP_SERVERS, REPORTS_KAFKA_TOPIC, REPORTS_KAFKA_RETENTION_MS,
  REPORTS_KAFKA_RETENTION_BYTES and OUTBOX_POLL_DELAY_MS. The broker topology and data-tier
  retention are declared in Compose and Terraform as CLUSTER_ID, KAFKA_NODE_ID, KAFKA_PROCESS_ROLES,
  KAFKA_CONTROLLER_QUORUM_VOTERS, KAFKA_CONTROLLER_LISTENER_NAMES, KAFKA_LISTENER_SECURITY_PROTOCOL_MAP,
  KAFKA_LISTENERS, KAFKA_ADVERTISED_LISTENERS, KAFKA_LOG_DIRS, KAFKA_LOG_RETENTION_HOURS,
  KAFKA_LOG_RETENTION_BYTES, KAFKA_HEAP_OPTS, KAFKA_AUTO_CREATE_TOPICS_ENABLE, KAFKA_NUM_PARTITIONS,
  KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS, KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR,
  KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR and KAFKA_TRANSACTION_STATE_LOG_MIN_ISR.
  Preserve the cluster identity and listener topology when retaining Kafka volumes.
- **n8n:** N8N_ENABLED, N8N_WEBHOOK_URL, N8N_WEBHOOK_SECRET, N8N_ALLOW_INSECURE_INTERNAL,
  N8N_MAX_ATTEMPTS, N8N_FAILED_EVENT_RETRY_MS, N8N_RECOVERY_BATCH_SIZE,
  N8N_FAILED_EVENT_MAX_BACKOFF_MS, N8N_RECOVERY_DELAY_MS, N8N_EDITOR_BASE_URL, WEBHOOK_URL,
  N8N_HOST, N8N_PORT, N8N_PROTOCOL, NODE_FUNCTION_ALLOW_BUILTIN, EXECUTIONS_DATA_PRUNE,
  EXECUTIONS_DATA_MAX_AGE, N8N_ENFORCE_SETTINGS_FILE_PERMISSIONS, N8N_BLOCK_ENV_ACCESS_IN_NODE,
  N8N_DIAGNOSTICS_ENABLED, N8N_PERSONALIZATION_ENABLED, DB_TYPE, DB_POSTGRESDB_*, N8N_RUNNERS_ENABLED,
  N8N_PUBLIC_API_DISABLED and EXECUTIONS_DATA_SAVE_ON_*. The root Compose aliases the automation
  switch and webhook settings as LOCAL_N8N_ENABLED, LOCAL_N8N_WEBHOOK_URL,
  LOCAL_N8N_WEBHOOK_SECRET, LOCAL_N8N_MAX_ATTEMPTS,
  LOCAL_N8N_FAILED_EVENT_RETRY_MS, LOCAL_N8N_FAILED_EVENT_MAX_BACKOFF_MS and
  LOCAL_N8N_RECOVERY_DELAY_MS. Local settings live in Compose. The cloud provisioner sets
  automation off. Do not put webhook credentials in URLs.
- **Geocoding:** GEOCODING_ENABLED, GEOCODING_BASE_URL, GEOCODING_TIMEOUT_MS,
  GEOCODING_CACHE_TTL_SECONDS, GEOCODING_MAX_RESULTS and GEOCODING_USER_AGENT. Defaults are
  declared in Spring. Verify the correct provider before injecting a key.
- **Frontend:** VITE_OIDC_AUTHORITY, VITE_OIDC_CLIENT_ID, VITE_API_PROXY_TARGET, VITE_MAP_TILE_URL
  and VITE_USE_POLLING are public runtime/build configuration. The local Compose and ignored
  frontend/.env.local supply settings. QA and PROD use environment-specific same-origin routing
  or build configuration as appropriate; live settings unverified.

## GitHub Actions, E2E and AWS Academy

| Name | Consumer and requirement | Local storage and status | QA storage and status | PROD storage and status | Configuration or rotation |
|---|---|---|---|---|---|
| AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_SESSION_TOKEN | AWS Academy session triple for AWS CLI/Terraform and GitHub deployment, promotion, rollback and cloud planning. Required together. | AWS shared credentials file, normally ~/.aws/credentials or AWS_SHARED_CREDENTIALS_FILE, or process environment. Profile names huellamap-qa and huellamap-prod were listed; populated credentials and expiry unverified. | GitHub environment qa. All three names present; validity unverified. | GitHub environment prod expected by workflows. Unverified. | Obtain a fresh triple from the correct Academy session. Validate caller account before updating. Use scripts/refresh-aws-credentials.ps1 with the intended environment and scope and use its secure prompt or protected process input. Replace all three together; never reuse the QA triple for PROD. |
| QA_E2E_USER_A_USERNAME, QA_E2E_USER_A_PASSWORD, QA_E2E_USER_B_USERNAME, QA_E2E_USER_B_PASSWORD | Authenticated QA Reports E2E. Required for the QA gate. | Local-mode Reports E2E provisions disposable accounts through OIDC. For an authorized external run, use a protected process environment. | GitHub environment qa. All four names present. Account usability and secret contents unverified. | N/A. No equivalent production test-account injection declared. | Maintain two distinct, enabled, least-privileged USER accounts with usable non-temporary passwords and no blocking required actions. Change one account pair at a time and validate the authenticated gate. Never use production or administrator identities. |
| IDENTITY_TEST_USERNAME, IDENTITY_TEST_PASSWORD | Isolated Identity OIDC integration runner. Required for that test invocation. | Ignored standalone Identity .env, disposable test script inputs or its template defaults. Standalone .env missing at audit time; current values unverified. | N/A. QA uses the four E2E account variables. | N/A. | Use generated disposable test accounts and the isolated Compose project. |
| GITHUB_TOKEN / GH_TOKEN | Job-scoped GitHub API authorization, including release verification. Required where the workflow reads GitHub. | Local GitHub CLI credential store for administrative commands. No project secret required. | Workflow-generated token as configured. | Same workflow-generated token; runtime unverified. | Limit permissions in workflow definitions and use an authenticated CLI session for maintenance. Avoid persistent personal tokens in repository files. |

Other deployment inputs include AWS_PROFILE, AWS_DEFAULT_PROFILE, AWS_REGION, AWS_DEFAULT_REGION,
TF_DATA_DIR and approved environment/account inputs. AWS_SECURITY_TOKEN is a legacy variable
the wrapper clears to avoid overrides. E2E_API_BASE_URL, IDENTITY_ISSUER, IDENTITY_CLIENT_ID,
IDENTITY_REDIRECT_URI and IDENTITY_FORWARD_HEADERS control the test endpoint and public OIDC flow.
Release manifests, ECR image digests, SSM release pointers and lb_certificate_arn are deployment
metadata. AWS manages the ACM certificate key. The repository does not configure a Cloudflare or
dynv6 API token as an application secret.

## Findings for follow-up

1. The deployment script concatenates service bundles into one .app-secrets.env and supplies it to
   each selected application container. A service can receive sibling credentials and duplicate keys
   share one namespace. Scope runtime files and Compose env_file entries per service in a separate
   deployment hardening change.
2. The user-edited Groq configuration is present locally, but the running Reports container still
   needs recreation to receive it. Test with a non-sensitive photo only after authorizing a real
   inference.
3. Verify PROD environment creation and access, QA/PROD SSM parameter metadata, and actual
   Academy-session validity with the appropriate environment owner. This audit verified names only.
