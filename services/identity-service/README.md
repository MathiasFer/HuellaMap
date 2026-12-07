# HuellaMap Identity Service

Identity Service is the official Keycloak server packaged as the existing
`identity-service` image. It uses Keycloak's built-in login, registration,
password reset, OpenID Connect, JWT, refresh and logout behavior. There is no
separate Spring Boot identity API or custom login theme.

## Image and runtime contract

- Official Keycloak image: `quay.io/keycloak/keycloak:26.8.2` (pinned in both Docker build stages).
- Build context: `services/identity-service`; the existing CI pipeline tags and publishes it as
  `huellamap/identity-service` and promotes the same digest between environments.
- Container port: `8080`; relative path: `/auth`.
- Production host binding remains `127.0.0.1:8081`; host Nginx serves `/auth/`.
- Existing release readiness URL remains `/auth/realms/master/.well-known/openid-configuration`.
- The HuellaMap realm is imported at first creation and is not re-imported over an existing realm.
  Existing users and passwords are therefore not replaced by ordinary container restarts or image
  deployments. Later realm-policy changes require an explicit Keycloak administration change.
- Keycloak uses PostgreSQL at the existing `keycloak` database and `keycloak` role. No database
  server or Terraform resource is added here.
- `JAVA_OPTS_APPEND` caps the JVM heap at 512 MiB. The local Compose stack has a 1 GiB memory
  limit; the existing application instance size is unchanged.

The image contains only the realm's non-secret client and role configuration. Database
credentials, bootstrap administrator credentials, and the environment-specific hostname are
provided at runtime from `/huellamap/<environment>/app/secrets/identity-service`.

## Realm capabilities

The `huellamap` realm enables self-registration, login, password reset and profile fields
(username, first name, last name and email). The built-in login, registration and password-reset
screens use Spanish (`es`) as the default and only supported locale. Because the realm is imported
only at first creation, applying this localization to an existing realm requires the explicit
Keycloak administration change described above. Email verification is disabled until a trusted SMTP
configuration exists. Password-reset email delivery also requires environment-specific SMTP
configuration; the reset flow is enabled but cannot deliver messages until SMTP is configured.
New users receive `USER` as the realm default role. `ADMIN` and
`ORGANIZATION` are not self-assignable and are reserved for authorized Keycloak administrators.

The realm has two public native-application OIDC clients. Both require Authorization Code Flow
with PKCE S256, disable implicit flow and Resource Owner Password Credentials, have no client
secret, and receive the `reports-service` audience in access tokens.

| Setting | Android / Capacitor | Windows / Electron |
|---|---|---|
| Client ID | `huellamap-android` | `huellamap-desktop` |
| Client type | Public, no secret | Public, no secret |
| Flow | Authorization Code + PKCE S256 | Authorization Code + PKCE S256 |
| Exact redirect URI | `com.huellamap.app://auth/callback` | `http://127.0.0.1:49152/oauth/callback` |
| Exact post-logout redirect | `com.huellamap.app://auth/logout` | `http://127.0.0.1:49152/oauth/logout` |

The Electron application must open the system browser and bind its loopback callback on
`127.0.0.1:49152` before starting authorization. It must not use an embedded browser or client
secret. Android must register the fixed `com.huellamap.app` callback scheme with Capacitor.
Both clients must generate and validate unpredictable `state` and `nonce` values, validate the
nonce in the ID token, and store refresh tokens using platform-protected storage.

For QA, the issuer is:

`https://qa.huellamap.dynv6.net/auth/realms/huellamap`

The discovery document is:

`https://qa.huellamap.dynv6.net/auth/realms/huellamap/.well-known/openid-configuration`

The client uses the discovery document's `authorization_endpoint`, `token_endpoint`,
`end_session_endpoint`, and `jwks_uri`; it must not construct endpoint paths independently.
Logout uses the discovered end-session endpoint, `client_id`, the current refresh token and the
matching registered `post_logout_redirect_uri`.

## Reports Service JWT validation

Spring Security must validate the JWT access token using the realm's discovered JWKS and require:

- Signature: a trusted algorithm/key from the discovered JWKS; reject unsigned or unexpected algorithms.
- Issuer: exactly `https://qa.huellamap.dynv6.net/auth/realms/huellamap`.
- Expiration (`exp`) and not-before (`nbf`) claims.
- Audience: `reports-service`.
- Authorization: realm roles from `realm_access.roles`, such as `USER` or `ADMIN`.

Use the JWT `sub` as the stable user identifier for ownership references. Do not trust a username
or a role passed in a request body. Production URL/issuer values must be environment-specific.

## Local development and tests

The example values in `.env.example` are disposable local-only credentials. Never reuse them in
QA, production, or for real user accounts.

From the repository root in PowerShell:

```powershell
Copy-Item services/identity-service/.env.example services/identity-service/.env
docker compose --env-file services/identity-service/.env -f services/identity-service/compose.yaml up --build -d
```

Open `http://127.0.0.1:8080/auth/` to use Keycloak's built-in screens. Run the tests:

```powershell
python tests/identity/test_realm_config.py
bash tests/identity/run-integration.sh
```

The integration script starts a real local Keycloak/PostgreSQL stack, registers a disposable
user, performs an Authorization Code + PKCE exchange, validates JWT signatures and claims,
tests role restrictions, refresh and logout, restarts Keycloak, and checks that the user persists.
It uses a unique Compose project and removes its test-only database volume on exit; the separate
local development Compose volume is not affected.

## QA secret preparation and deployment blocker

The existing database credential is `/huellamap/qa/data/postgres/keycloak-password`; it must not
be regenerated or overwritten. The only new parameter is
`/huellamap/qa/app/secrets/identity-service` (SecureString), which combines runtime settings with
the existing database password and a separately prompted bootstrap administrator password.
The account-guarded provisioning command is:

```powershell
.\scripts\provision-identity-secrets.ps1 -AwsProfile huellamap-qa
```

This command is provided for the owner and has not been run. It refuses to overwrite an existing
identity parameter and never prints password values. The EC2 instance role must be able to read
`/huellamap/qa/app/secrets/identity-service` in addition to the already-used release parameters.

**Do not deploy real-user authentication until TLS is verified from the application instance to
the origin.** Public Cloudflare HTTPS alone does not prove that the Cloudflare-to-origin hop is
encrypted. This implementation does not change DNS, ACM, the ALB, or infrastructure. The local
development stack uses HTTP only with disposable test credentials.

## Deferred

Organization administration workflows, custom user tables/business mapping, social login, API
keys, custom themes, frontend screens, Android APK/Electron EXE packaging, Reports Service,
full-system load tests, and end-to-end application tests remain outside HM-23.
