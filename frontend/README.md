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

The landing page previews up to three reports returned by the public reports API and links to the full listing. The public listing at `/reports` is the search page (see below); details are fetched by URL ID. Report cards currently use species illustrations, and details do not render available image binaries or a gallery.

Vite's development server serves the SPA fallback for direct route loads. The deployed static host must continue to use its existing SPA fallback for the same deep links.

## Report search (HM-50)

`/reports` calls the public `GET /api/search/reports` route of Search Service. The empty query is the
default listing (newest first). The page supports free text, any-of type/species/sex, all-of colours
(up to five), exact breed, locality, size and age range, a radius around a centre chosen with browser
geolocation or a map click (1 km to 100 km), sorting (relevance, newest, oldest, expiring soon, and
distance only with a centre), and pages of 20. The whole search lives in the URL (`q`, `type`,
`species`, `sex`, `breed`, `color`, `locality`, `animalSize`, `ageRange`, `lat`, `lng`, `radius`,
`sort`, `page`), so it can be shared and survives back/forward navigation.

The search centre, whether from geolocation or a map click, is rounded to 3 decimals (about 110 m)
before it reaches the URL or the request: the same precision as public report coordinates. The
centre moves at most about 80 m, which is small against the smallest offered radius of 1 km. The
page pins `strict-origin-when-cross-origin`, so map tile and gateway requests never receive the
search URL as a referrer, and the frontend has no logging or telemetry of the location.

Search results carry the public coordinates already approximated by Search Service; the map shows
markers only for results that have them, and every result stays in the list. Selecting a marker
opens the report. No bearer token is sent: the route is anonymous, and a supplied token would be
validated against the strict Search audience that web session tokens do not need.

`VITE_SEARCH_API_BASE_URL` sets the Search origin (empty means same origin; HTTPS is required except
for loopback). In QA the route is served by the API Gateway stage URL documented in
`docs/hm-44-gateway-integration.md`. When the route is not deployed behind the configured origin
(HTTP 404), the page tells the user that search is unavailable and falls back to the plain Reports
listing. When the URL carried criteria, it also states that none of them were applied and offers to
clear them. For local development, `VITE_SEARCH_PROXY_TARGET` points the Vite `/api/search` proxy at a
running Search Service; otherwise it uses `VITE_API_PROXY_TARGET`.

Tests: `src/search/searchCriteria.test.ts` and `src/searchApi.test.ts` (unit),
`src/pages/ReportsPage.test.tsx` (functional, mocked `fetch`), and
`tests/e2e/test_search_browser.py` (Chromium against the production build with a mocked Search API
and synthetic seed; it is not a real-backend integration test). Regenerate the seed with
`python tests/e2e/fixtures/make_search_seed.py`.

## Report statistics (HM-51)

`/analytics` shows the descriptive indicators of `GET /api/analytics/reports/dashboard`: total
reports, current status, closures by reason, removals by moderation, declared resolutions and their
rate, median and p90 resolution time, distributions by type, species, status and locality, and the
trend of created reports and declared resolutions. Filters are whole months (`from`/`to` as
`YYYY-MM`, at most 36 months; empty uses the service default of three months), granularity
(day, week, month) and one type, one species and one locality; they live in the URL. The page always
shows the range and time zone the service actually used.

Access: the route requires a session (anonymous visitors go to `/login`), and the navigation entry
and page are offered only when the access token carries the `ADMIN` or `ORGANIZATION` realm role.
That check is a hint; Analytics Service authorizes every request and its 403 shows the same
access-denied state. If a request fails with 401 or a gateway/CORS network error while the token
lacks the `analytics-service` audience, the page offers a fresh Authorization Code + PKCE sign-in
that adds the optional scope `analytics-service-audience` (`VITE_ANALYTICS_OIDC_SCOPE` overrides it).
The default scope is unchanged, so realms without that optional scope keep working for every other
page. The refresh token keeps the granted scope.

Privacy: a suppressed response (`privacy.suppressed`) shows no figures and does not reveal the
cohort size. Withheld values (`null`) appear as «Reservado», never as zero, with no bar or line
segment, and the page never derives a value from totals or differences. Data quality from
`dataStatus` (history coverage, open quarantine, minimal v1 data, service warnings) is shown above
the figures and incomplete data is labelled «Datos incompletos». The service `notice` is shown
verbatim.

`VITE_ANALYTICS_API_BASE_URL` sets the Analytics origin (HTTPS except loopback); locally,
`VITE_ANALYTICS_PROXY_TARGET` points the Vite `/api/analytics` proxy at the service (its standalone
compose listens on `127.0.0.1:8484`). Charts are plain SVG and HTML, with no chart dependency; each
has a data table.

Tests: `src/analytics/analytics.test.ts` (unit), `src/pages/AnalyticsPage.test.tsx` (functional,
mocked `fetch` and session), and `tests/e2e/test_analytics_browser.py` (Chromium against the
production build with synthetic unsigned sessions, a mocked Analytics API and a mocked OIDC
discovery document; not a real-backend or Keycloak integration test).

## Organizations and administration (HM-73)

| Route | Who | What |
| --- | --- | --- |
| `/organizations` | Any account | Its organizations, application form and invitation code |
| `/organizations/:id` | Members | Batches, exports, members, profile and webhook |
| `/admin/external-posts`, `/admin/external-posts/:postId` | `ADMIN` | External candidates: publish, add as a source, link, keep, reject, withdraw |
| `/admin/organizations` | `ADMIN` | Approve, reject and suspend organizations |

Batches and exports are offered only with the `ORGANIZATION` role, membership and an approved organization. The screens only decide what to
offer: the services check every request again. There is no control to turn on automatic publication; the page only shows its state.

An upload keeps its batch identifier until it succeeds, so repeating it after a lost answer does not create another batch.

The Organization Service has its own audience. When the token lacks it, the page offers a sign-in with the optional scope
`organization-service-audience` (`VITE_ORGANIZATION_OIDC_SCOPE` overrides it) and keeps the optional scopes already granted. The realm does
not have that scope yet (HM-68, #206): until then Keycloak answers `invalid_scope` and the sign-in page shows an error.

`VITE_ORGANIZATION_API_BASE_URL` sets the origin of the service (HTTPS except loopback). Locally, `VITE_ORGANIZATION_PROXY_TARGET` points the
Vite proxy at it (its own compose listens on `127.0.0.1:8487`). Where the service is not routed, the pages say that the section is not
available.

Tests: `src/pages/OrganizationPages.test.tsx`, `src/pages/AdminExternalPosts.test.tsx` and
`tests/e2e/test_organization_moderation_browser.py` (Chromium with a mocked backend and synthetic sessions).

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

## Android and Windows packages (HM-49)

`apps/android` (Capacitor) and `apps/desktop` (Electron) package this same build; see
`docs/hm-49-native-packaging.md`. Platform code lives in `src/platform/` and is inert in the
browser (`VITE_PLATFORM` unset). `VITE_API_BASE_URL` prefixes `/api/...` requests for the Android
build; `VITE_OIDC_ISSUER`, `VITE_OIDC_REDIRECT_URI` and `VITE_OIDC_POST_LOGOUT_REDIRECT_URI` set
the native Keycloak clients' redirects. A `2xx` HTML answer on the Search or Analytics route (a
host's SPA fallback) is treated like a `404`: the route is not deployed there.

## Deferred follow-up findings

These items belong to subsequent Jira tasks and are intentionally not implemented as part of HM-28:

- **Public report access and ownership authorization:** Display animal photographs in public report cards and available photographs or a gallery on report details. Investigate image retrieval for anonymous visitors and authenticated non-owners while retaining private S3 storage, report visibility rules, and server-side ownership authorization.
