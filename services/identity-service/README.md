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
  deployments. In the clean stack, a one-off task (`infrastructure/realm/reconcile.py`) applies later
  changes of the realm file. In the previous stack they are an explicit administration change.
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

The realm has two public native-application OIDC clients and one public browser client. All
three require Authorization Code Flow with PKCE S256, disable implicit flow and Resource Owner
Password Credentials, have no client secret, and receive the `reports-service` audience in access
tokens. None of the HuellaMap clients has optional client scopes, so `offline_access` cannot be
requested.

| Setting | Android / Capacitor | Windows / Electron |
|---|---|---|
| Client ID | `huellamap-android` | `huellamap-desktop` |
| Client type | Public, no secret | Public, no secret |
| Flow | Authorization Code + PKCE S256 | Authorization Code + PKCE S256 |
| Exact redirect URI | `com.huellamap.app://auth/callback` | `http://127.0.0.1:49152/oauth/callback` |
| Exact post-logout redirect | `com.huellamap.app://auth/logout` | `http://127.0.0.1:49152/oauth/logout` |

The `huellamap-web` client uses the same public Authorization Code + PKCE S256 flow with the exact
web redirects listed in the realm file (`/oidc/callback` on the local and QA origins) and no client
secret.

The Electron application must open the system browser and bind its loopback callback on
`127.0.0.1:49152` before starting authorization. It must not use an embedded browser or client
secret. Android must register the fixed `com.huellamap.app` callback scheme with Capacitor.
All clients must generate and validate unpredictable `state` and `nonce` values, validate the
nonce in the ID token, and store refresh tokens using platform-protected storage.

## Token and session policy

| Setting | Value | Effect |
|---|---|---|
| Access token lifespan | 300 seconds | New access JWTs expire after five minutes. |
| SSO session idle timeout | 1800 seconds | A session without activity ends after 30 minutes. |
| SSO session maximum lifespan | 86400 seconds | A session ends after 24 hours regardless of activity. |
| Refresh token rotation | Enabled | Each successful refresh issues a new refresh token. |
| Refresh token maximum reuse | 0 | The previous refresh token is rejected after rotation. |
| PKCE | S256 per public client | Authorization requests must use a valid S256 verifier. |
| Offline access | Not assigned | `offline_access` is absent from default and optional client scopes. |

A refresh token is revoked on logout, rotation, idle timeout, or maximum session lifetime. A
previously issued access JWT cannot be revoked before its `exp` because Reports Service validates
it statelessly; therefore, logout stops renewal immediately but an already issued access token may
remain accepted for the rest of its original lifetime. JWTs issued before the rollout retain their
original expiry. Clients replace the stored refresh token after every refresh and never retry a
failed rotating token exchange automatically. Automatic refresh counts as Keycloak session activity,
so 30 minutes of SSO idle means 30 minutes without qualifying requests, not without user gestures.

The web client stores OIDC state and tokens in per-tab sessionStorage, not persistent localStorage.
The OIDC expiry timers and protected requests share a single refresh promise. On exchange failure
the client clears its tab session and waits for interactive sign-in, since the failed request may
already have consumed the refresh token. Public report reads remain available. Avoid cloning an
authenticated tab's storage into another web context. Future native clients must serialize refresh
and keep refresh tokens in Android Keystore-backed storage or Windows credential storage.

Because the realm is imported only at first creation, an existing environment requires an explicit
Keycloak administration update. In the `huellamap` realm:

1. Realm settings → Sessions: set SSO Session Idle to 30 minutes and SSO Session Max to 24 hours.
   Realm settings → Tokens: set Access Token Lifespan to 5 minutes, enable Revoke Refresh Token,
   and set Refresh Token Max Reuse to `0`.
2. Clients → each HuellaMap client → Advanced: set Proof Key for Code Exchange Code Challenge Method
   to `S256`.
3. Clients → each HuellaMap client → Client scopes: ensure `offline_access` is not a default or
   optional scope.
4. Realm settings → Localization: keep Spanish enabled and default.
5. Verify existing users and client redirects remain intact. Coordinate the frontend deployment and
   policy update so active clients share a single refresh before strict rotation is enabled. Run the
   browser and API checks with existing test accounts after the update.

## Account Console

Authenticated web users can open the Keycloak Account Console from the `Mi cuenta` navigation link.
The link is derived from the configured realm issuer, so it uses the environment-specific host and
does not hardcode a QA or production URL. The Account Console provides profile, email, password,
and session management without adding custom identity tables or screens to HuellaMap.

## Optional Google sign-in

Keycloak has a native Google identity provider. Keep it disabled until each environment has its own
Google OAuth **Web application** client and consent-screen configuration. Register the exact HTTPS
redirect shown by Keycloak for the provider alias, for example
https://qa.huellamap.dynv6.net/auth/realms/huellamap/broker/google/endpoint. Web, Android, and desktop
continue to use their existing Keycloak callbacks.

Keep the Google credential in the environment's approved secret store and configure it on the
server through authorized Keycloak administration. Injecting a secret into the container alone does
not configure the provider. Keep provider token storage and Trust Email off until explicitly reviewed,
retain the first-broker-login account-linking verification, and avoid identity-provider mappings that
grant privileged roles. Validate the consent screen, duplicate-account handling and linking in QA
before making the provider visible. No provider, credentials, or sign-in button are enabled here.

See the [Keycloak Server Administration Guide](https://www.keycloak.org/docs/latest/server_admin/).

For QA, the issuer is:

`https://qa.huellamap.dynv6.net/auth/realms/huellamap`

The discovery document is:

`https://qa.huellamap.dynv6.net/auth/realms/huellamap/.well-known/openid-configuration`

Clients use the discovery document's `authorization_endpoint`, `token_endpoint`,
`end_session_endpoint`, and `jwks_uri`; they must not construct endpoint paths independently.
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
user, performs an Authorization Code + PKCE exchange, validates JWT signatures, issuer, audience,
five-minute lifetime, UUID subject, no offline-access scope, role restrictions, refresh rotation
and replay rejection, logout revocation, restart persistence, and existing-user login. It also
checks that all three clients reject missing/plain PKCE and unregistered redirects. The test
then temporarily sets four-second access tokens and short SSO idle and maximum lifetimes on
its isolated Compose realm. Its test-only volume is removed on exit.

Run the browser session scenario against the root Compose stack after the realm policy is
applied. Use the Python, Playwright, Chromium and OpenSSL setup in
[Reports photo integration validation](../../docs/reports-photo-validation.md), then run
```powershell
py tests/e2e/test_identity_session_browser.py
```
The browser scenario advances the client-side timer through a short first expiry hint and
exchanges real Keycloak tokens. The isolated Keycloak test verifies actual server expiration
separately. Run tests using the same callback port sequentially.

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

Organization administration workflows, custom user tables/business mapping, Google provider
enablement, API keys, custom themes, Android APK/Electron EXE packaging, full-system load tests,
and production deployment remain outside this identity-service change.
