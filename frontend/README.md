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

Photo selection does not start AI analysis. The user may explicitly send a copy to Groq through the authenticated /api/reports/analyze-image endpoint and can edit the Spanish suggestions. Photo publication consent is separate. Root Compose disables Groq by default; configure LOCAL_GROQ_ENABLED and LOCAL_GROQ_API_KEY in the ignored root .env to activate it. Do not use a VITE_* variable for the key.

## Location selection

The report create/edit form uses one location picker for manual address entry, provider-backed
autocomplete, reverse geocoding, an interactive Leaflet/OpenStreetMap map with marker selection,
and a crosshair current-location control. Autocomplete and reverse geocoding call the public
`/api/geocoding/search` and `/api/geocoding/reverse` endpoints; the browser never receives provider
credentials. The map tiles can be overridden with `VITE_MAP_TILE_URL`.

Selecting a suggestion or map point stores approximate manual accuracy (100 m); browser geolocation
uses the accuracy reported by the device. Reports Service rounds the point to about 100 m before
storing it in PostGIS and never persists accuracy below 50 m, so the authenticated edit form restores
the stored approximate point rather than a higher-precision original. Permission denial, unavailable
location, and timeouts show Spanish guidance and never block publishing from an address alone. When
an edit removes a previous point, the form sends `clearCoordinates=true` instead of retaining stale
data.

Run frontend checks and build:

```powershell
Push-Location frontend
npm ci
npm run typecheck
npm test
npm run build
Pop-Location
```

## Application routes

The SPA uses React Router for the public landing page (`/`), public report list (`/reports`), public report details (`/reports/:id`), and the authenticated dashboard (`/dashboard`). Anonymous access to the dashboard is sent to `/login`, which starts the existing OIDC Authorization Code + PKCE flow directly; after the OIDC callback, a validated in-app destination is restored. The existing callback remains `/oidc/callback`, and unknown paths show a not-found page.

The landing page previews up to three reports returned by the public reports API and links to the full listing. The public listing loads subsequent API pages when requested; details are fetched by URL ID. Report cards currently use species illustrations, and details do not render available image binaries or a gallery.

Vite's development server serves the SPA fallback for direct route loads. The deployed static host must continue to use its existing SPA fallback for the same deep links.

## OIDC client

Client ID: `huellamap-web` (public, Authorization Code, PKCE S256, no password grant or embedded secret).

Issuer:

- Local: `http://localhost:8180/auth/realms/huellamap`
- QA: `https://qa.huellamap.dynv6.net/auth/realms/huellamap`

Exact redirect URIs:

- Development: `http://localhost:5173/oidc/callback`
- QA: `https://qa.huellamap.dynv6.net/oidc/callback`

Post-logout redirects are the matching origins with `/` (`http://localhost:5173/` and `https://qa.huellamap.dynv6.net/`). The SPA validates OIDC state and nonce through `oidc-client-ts`, uses PKCE S256, and renews access tokens with the returned refresh token.

The version-controlled realm JSON defines the client for new realm imports. QA already has an initialized realm, and realm import is not an update mechanism: an authorized Keycloak administrator must create/update this client in the existing QA realm with the exact settings above, the two matching web origins, and the `reports-service-audience` client scope before using the deployed SPA. Do not edit the Android or desktop clients.

The same import limitation applies to an existing local Keycloak data volume. If local Keycloak shows “Client not found” after changing the realm JSON, update `huellamap-web` in that local realm or use a clean disposable realm; restarting the existing volume does not re-import client changes.

Reports Service supports `LOST`, `SIGHTED`, `FOUND`, and `ADOPTION` as distinct API values. The UI presents them as “Perdido”, “Avistado”, “Encontrado”, and “En adopción”.

The frontend is emitted as static `dist/` content. Existing CI packages it and the existing QA release flow promotes it; the Nginx SPA fallback and `/api` proxy are reused.

## Deferred follow-up findings

These items belong to subsequent Jira tasks and are intentionally not implemented as part of HM-28:

- **Public report access and ownership authorization:** Display animal photographs in public report cards and available photographs or a gallery on report details. Investigate image retrieval for anonymous visitors and authenticated non-owners while retaining private S3 storage, report visibility rules, and server-side ownership authorization.
