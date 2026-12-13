# HM-36 Independent Identity and Reports Delivery

## Identity-only QA cutover

The existing QA application on EC2 runs Keycloak 26.8.2 at digest
`sha256:8223d2afbbdeaa2c9fc0754a594b60e56193fa3da5bf550c17661537c2c5f3b6`.
The authoritative issuer is `https://qa.huellamap.dynv6.net/auth/realms/huellamap`.
Real Reports uses that issuer and audience `reports-service`, but fetches
JWKS through Docker DNS at `http://identity-service:8080/auth/realms/huellamap/protocol/openid-connect/certs`.
The HTTPS ALB still forwards to the EC2 frontend and Nginx. Therefore stopping
the EC2 Keycloak container before changing the Reports JWKS transport will
break authenticated Reports requests when JWKS must be fetched.

1. Review a single-key Reports configuration migration to the current HTTPS
   issuer's JWKS endpoint. Preserve the RDS activation and the current
   Reports image, issuer and audience. Do not rerun the generic Reports
   provisioning script. It also rewrites storage and database settings.
   Validate from the real EC2 network with TLS and protected-route checks
   before introducing an Identity task. Preserve prior parameter version
   and same-digest service rollback.
2. Prepare a QA-only task definition pinned to the existing Keycloak digest,
   with LabRole solely as execution role, no task role, the existing Identity
   RDS endpoint and DB role, independent SSM references, and JDBC
   `sslmode=verify-full`. Do not use the pilot's realm import, bootstrap
   admin, isolated issuer, or disposable PostgreSQL. Capture the active RDS
   snapshot and database schema and session fingerprints without user data.
3. Scope task ingress to the HTTPS ALB security group and keep RDS ingress
   scoped to the task SG. Stage an IP target group and readiness without
   assigning public incoming traffic. Keep EC2 frontend and Reports default
   routing. Reserve an HTTPS listener rule under the existing QA hostname
   for `/auth` and `/auth/*` only. The API Gateway JWT issuer and existing
   integration remain unchanged for Identity-only migration.
4. Create a disposable pre-cutover browser session, capture the issuer and
   JWKS key-ID set, and check refresh and Reports access. Confirm persistent
   sessions on the deployed runtime and define the rollback timer. Prevent
   incompatible overlapping writers. Suspend the old Keycloak writer at
   the approved boundary, start the single same-digest ECS task and require
   readiness before enabling the listener rule. In-flight authorization may
   need a fresh login attempt. Confirm an existing SSO session can refresh
   and new PKCE login, logout and token reuse protection still work. Verify
   canonical JWKS retrieval from Reports and exercise frontend login.
5. On failure remove the HTTPS forwarding rule, stop the new writer,
   re-enable the previous EC2 Keycloak service against the same RDS database
   and verify Reports JWT and browser flows. Retain the original EC2
   capacity because it still serves Reports and the frontend. Document the
   schema and session results before scaling Identity independently.

No live changes were made. Identity remains independently eligible after its
own prerequisites. Reports image storage is outside the Identity gate.

## Reports HA acceptance thresholds

Use authenticated requests for a known synthetic photo. Capture the exact
bytes or SHA-256, status, timestamp and latency for every sample. Start with a
60-second healthy baseline. Run five sequential probes per second over each
broker stop, hold the surviving node for at least 45 seconds, restore and
confirm readiness before repeating for the other node. Each direction must pass:

- No invalid bytes or ownership or mTLS regression.
- Zero 5xx during the baseline and after convergence.
- At most 1% failed owner reads over the complete stop/hold/restore scenario.
- At most 10 seconds to report continuous healthy responses after a stop.
- Healthy p95 no greater than twice the measured baseline p95 or 500 ms,
  whichever is higher.
- During an injected simultaneous expiry, neither node serves storage bytes.
  After authorized recovery, subsequent reads must return the exact payload.

The previous observed result was 24/287 failures, with recovery in
20.675 and 28.634 seconds, so it would fail these thresholds. The new
adapter attempts one additional GET on transient transport and upstream
failure through a fresh connection. It does not retry POST or DELETE or
override certificate failures. A 503 response distinguishes temporary
unavailability and does not count as a successful read. NLB TCP readiness
cannot prove scoped credentials, TLS or object readiness. Any replacement
health check needs an authenticated fixed-object probe with a bounded timeout
and no caller-provided bucket or key.

## Certificate delivery

The observed EFS failure is a runtime NFS authorization failure on the
publisher. The same access point mounted via anonymous TLS in read-only
mode, so reachability, path creation and basic access point integrity are
established. The configured access point forces UID/GID 10001 and root
directory mode 0700. The failure occurred at mount, before file-mode write
checks. LabRole simulation allowed ClientMount and ClientWrite, and the
publisher had the expected assumed role. This does not establish a real
NFS authorization decision, and no SCP denial has been observed.

Before changing account permissions, use EFS IAM audit evidence or an
authenticated mount against the same access point and file system policy
to distinguish helper signing identity from policy evaluation. Preserve TLS
and anonymous read-only access. If the permitted EFS path is unavailable,
a bounded mTLS renewal endpoint on the existing broker path is an alternative.
Put issuance behind a separate process, restrict it to the Reports client
identity and a clientAuth-only short-lived certificate, and retain the
generated private key inside the task by accepting only a CSR. Authenticate
the renewal with the currently valid client certificate. Validate the
issued SAN, chain, validity and key match before atomically replacing the
store, and re-open TLS without replacing or restarting the ECS task.
Explicitly reject expired and unauthorized bootstrap identities. This
alternative has not been implemented or demonstrated in Fargate.
