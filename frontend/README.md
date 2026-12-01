# HuellaMap Web

The React/Vite application uses Keycloak Authorization Code Flow with PKCE and the existing Reports Service API. The browser only receives public OIDC configuration; it contains no client secret or Groq key.

## Local development

From the repository root, start the existing local Reports, Keycloak, PostgreSQL, Kafka, S3 mock and n8n stack:

```powershell
docker compose -f services/reports-service/compose.yaml up -d --build
Copy-Item frontend/.env.example frontend/.env.local
Push-Location frontend
npm ci
npm run dev
Pop-Location
```

Open `http://localhost:5173`. Vite proxies `/api` to the Reports Service on port 8082. The OIDC authority uses local Keycloak on port 8180. The sample Compose credentials are for disposable local development only.

Image analysis is sent to the real authenticated `/api/reports/analyze-image` endpoint. The local Compose stack disables Groq by default; without a local `GROQ_API_KEY`, analysis can fail and the form remains usable for manual entry. Never put that key in a `VITE_*` variable.

Run frontend checks and build:

```powershell
Push-Location frontend
npm ci
npm run typecheck
npm test
npm run build
Pop-Location
```

## OIDC client

Client ID: `huellamap-web` (public, Authorization Code, PKCE S256, no password grant or embedded secret).

Issuer:

- Local: `http://localhost:8180/auth/realms/huellamap`
- QA: `https://matiasfernandezqa1.distribuidauce.org/auth/realms/huellamap`

Exact redirect URIs:

- Development: `http://localhost:5173/oidc/callback`
- QA: `https://matiasfernandezqa1.distribuidauce.org/oidc/callback`

Post-logout redirects are the matching origins with `/` (`http://localhost:5173/` and `https://matiasfernandezqa1.distribuidauce.org/`). The SPA validates OIDC state and nonce through `oidc-client-ts`, uses PKCE S256, and renews access tokens with the returned refresh token.

The version-controlled realm JSON defines the client for new realm imports. QA already has an initialized realm, and realm import is not an update mechanism: an authorized Keycloak administrator must create/update this client in the existing QA realm with the exact settings above, the two matching web origins, and the `reports-service-audience` client scope before using the deployed SPA. Do not edit the Android or desktop clients.

The same import limitation applies to an existing local Keycloak data volume. If local Keycloak shows “Client not found” after changing the realm JSON, update `huellamap-web` in that local realm or use a clean disposable realm; restarting the existing volume does not re-import client changes.

The backend currently defines `LOST`, `FOUND`, and `ADOPTION`, but no distinct `SIGHTED` enum. The UI presents `FOUND` as “Encontrado o avistado”; descriptions can distinguish a sighting. A separately stored sighting type requires a backend contract change.

The frontend is emitted as static `dist/` content. Existing CI packages it and the existing QA release flow promotes it; the Nginx SPA fallback and `/api` proxy are reused.
