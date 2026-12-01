# QA Reverse Proxy and Canonical Host

- Ticket: HM-22
- Related: ADR 0007 (automated CI/CD pipelines), HM-17 (load balancer)

## Canonical host

`https://qa.huellamap.dynv6.net`

The QA domain is served over HTTPS through the Cloudflare edge (HTTP 200 and
HTTPS 200 verified). Origin TLS at the load balancer remains unverified: DNS
records are not modified and no ACM certificate is provisioned by HM-22 -
HTTPS termination at the ALB with ACM is deferred. The Nginx entry therefore
listens on plain HTTP port 8080 on the instance, and the ALB forwards HTTP to
the target group.

## Entry point

- One Nginx instance per application instance, configured by
  `infrastructure/terraform/modules/compute/templates/huellamap-nginx.conf`.
- **Bind address:** `listen 8080 default_server;` plus `listen [::]:8080
  default_server;` - Nginx listens on **all interfaces** (0.0.0.0 and ::), so
  the existing ALB reaches it through the EC2 private network interface on
  port 8080. Only the **backend services** are loopback-restricted
  (`127.0.0.1:8081` / `127.0.0.1:8082`); the entry point itself must stay
  reachable on the private interface.
- The file is embedded in the instance user data (gzip + Base64, inside the
  16 KiB user-data limit) and written to
  `/etc/nginx/conf.d/huellamap.conf` by cloud-init - only if the file does not
  exist yet, so a running instance keeps its configuration across a metadata
  refresh that only rewrites user data.
- Services publish **only** on `127.0.0.1` (loopback); Nginx on port 8080 is
  the only published surface and the only port in the load balancer target
  group.

## Routing

| Match | Behaviour | Backend |
| --- | --- | --- |
| `GET /health` | static `200` (entry healthcheck for deploy/verify scripts) | - |
| `/auth` (exact, no slash) | `403` unless the ALB's `X-Forwarded-Proto` is `https`; otherwise `301` -> relative `/auth/` | - |
| `/auth/` | `403` unless the ALB's `X-Forwarded-Proto` is `https`; otherwise proxy, URI preserved | `http://127.0.0.1:8081` (Keycloak, `KC_HTTP_RELATIVE_PATH=/auth`) |
| `/api/reports` (exact) | `403` unless the ALB's `X-Forwarded-Proto` is `https`; otherwise proxy | `http://127.0.0.1:8082` (Reports Service) |
| `/api/reports/` | `403` unless the ALB's `X-Forwarded-Proto` is `https`; otherwise proxy, URI stripped of the prefix by the upstream context path | `http://127.0.0.1:8082` (reports service) |
| everything else (`/`) | static SPA from `/opt/huellamap/www`, `try_files $uri $uri/ /index.html` | - |

Loopback ports come from the deployment catalog
(`scripts/lib/release.sh: service_catalog_entry`):

| Service | Loopback port | Container port | Health path |
| --- | --- | --- | --- |
| `identity-service` (Keycloak) | `8081` | `8080` | `/auth/realms/master/.well-known/openid-configuration` |
| `reports-service` | `8082` | `8080` | `/actuator/health` |

`search-service` is deferred (ADR 0007); its ECR repository and Elasticsearch
infrastructure remain, but it is not routed and not in the catalog.

## Public URL in application code

Application sources never hardcode `qa.huellamap.dynv6.net`.
The deploy passes it explicitly:

```text
deploy-services.sh --public-url https://qa.huellamap.dynv6.net
```

which writes `/opt/huellamap/www/.public-url` and, for releases that declare
it, exports `HUELLAMAP_PUBLIC_URL` into the service environment (forwarded
from `reusable-deploy.yml`'s optional `public_url` input). Build-time
short-link/redirect generation (if any) must read this value.

The Nginx entry point only proxies authentication and Reports API requests
when the ALB reports an HTTPS client connection. The QA ALB HTTPS listener terminates TLS using the QA ACM certificate. A loopback-only SSM personal-testing path is documented in
`qa-personal-testing.md`; it does not change or satisfy the public TLS gate.

### Keycloak readiness and `KC_HTTP_RELATIVE_PATH=/auth`

Keycloak runs with `KC_HTTP_RELATIVE_PATH=/auth`, so every realm endpoint -
including the readiness probe - lives under the `/auth` prefix:

- direct (loopback, used by deploy/verify scripts):
  `http://127.0.0.1:8081/auth/realms/master/.well-known/openid-configuration`
- through the reverse proxy (external):
  `https://qa.huellamap.dynv6.net/auth/realms/master/.well-known/openid-configuration`

The proxy `location /auth/` uses `proxy_pass http://127.0.0.1:8081;` without
a URI part, so the full original URI is preserved and both paths resolve to
the same Keycloak endpoint. The deployment catalog health path therefore
includes the `/auth` prefix.

## Frontend web root

- Default path: `/opt/huellamap/www` (override with `HUELLAMAP_WWW_DIR`,
  used by the test suites).
- When a release binds a `frontend` artifact, the instance downloads it from
  S3, verifies `sha256`, extracts it, writes the `.release` marker and swaps
  the directory atomically.
- When no frontend release exists yet, cloud-init writes a placeholder page so
  `/` still answers 200 instead of 404.
- `verify-deployment.sh` fails fast when a manifest binds a frontend but the
  `.release` marker is missing or does not match.

## Verification

```bash
curl -fsS https://qa.huellamap.dynv6.net/health
curl -sI  https://qa.huellamap.dynv6.net/auth
curl -sI  https://qa.huellamap.dynv6.net/api/reports
```

Until the ALB has an HTTPS listener and verified origin TLS, `/auth` and
`/api/reports` are expected to return `403` from the public origin. Do not send
login credentials or bearer tokens to the public QA hostname while that guard
is active. The `/health` entry check remains `200`; this alone does not mean
the application services are available.

On the instance, verify the relative redirect and HTTP-origin guards without
credentials:

```bash
curl -sI -H 'X-Forwarded-Proto: https' http://127.0.0.1:8080/auth
curl -sI -H 'X-Forwarded-Proto: http' http://127.0.0.1:8080/auth
curl -sI -H 'X-Forwarded-Proto: http' http://127.0.0.1:8080/api/reports
```

The first request returns a relative `Location: /auth/`; the latter two return
`403`. The personal SSM access procedure is in `qa-personal-testing.md`.

## Changing the routing

Edit `infrastructure/terraform/modules/compute/templates/huellamap-nginx.conf`
and re-apply the stack. The file is written at instance boot only when absent;
existing instances need the config re-delivered (SSM) or an instance refresh
after a launch-template update.
