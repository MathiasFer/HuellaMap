# HM-62 — API reference

Run `docker compose -f contracts/openapi/compose.yaml up -d` and open `http://127.0.0.1:8098`. The viewer binds to loopback and does not persist authorization. It serves the centralized specifications without changing application access rules. Search, Analytics, Map and Organization provide native Swagger UI when local configuration enables it. Scraper, Enrichment and Deduplication use FastAPI's native documentation. Reports and Identity use the shared viewer. Browser requests from the shared viewer need service CORS permission; use the example requests below or the service-local UI when applicable.

| Service | Example request | Security |
|---|---|---|
| Identity | GET /auth/realms/huellamap/.well-known/openid-configuration | Public OIDC metadata. Discover authorization, token and JWKS URLs. Use Authorization Code with PKCE S256 and the appropriate service audience. |
| Reports | GET /api/reports?page=0&size=5 | Public listing. Mutations and own reports use a Bearer token; ownership and roles are enforced by the API. |
| Search | GET /api/search/reports?q=dog&page=0&size=5 | Anonymous reads, or a valid Bearer token when one is sent. |
| Analytics | GET /api/analytics/reports/summary?from=2026-01-01&to=2026-01-31 | Bearer token for the service audience with USER, ORGANIZATION or ADMIN. |
| Scraper | GET /api/scraper/status, POST /api/scraper/collections | ADMIN only, with the token of Reports. Counts and dates, never posts. |
| Enrichment | GET /api/enrichment/posts?limit=1 | Keycloak service-audience token and ADMIN. |
| Map | GET /api/map/reports?west=-78.52&south=-0.23&east=-78.48&north=-0.18&zoom=13 | Public viewport and density queries. Coordinates are approximate. |
| Organization | GET /api/organizations/mine | Bearer token with the organization-service audience. Member, owner and ADMIN checks depend on the operation. |
| Deduplication | GET /api/deduplication/assessments?limit=1 | Keycloak service-audience token and ADMIN. |

Run `python -m pip install -r contracts/openapi/requirements.txt` then `python contracts/openapi/validate.py`. The pull-request workflow validates schema structure, references and explicit access policies. Regenerate each FastAPI snapshot with `python contracts/openapi/export-python.py SERVICE` from its test environment. Specs and examples contain only synthetic values.

The Reports specification includes ADMIN moderation at /api/reports/admin/external-posts and the internal idempotent ingestion endpoint at /api/reports/organization-reports. The ingestion endpoint requires the Organization service account; a human ADMIN token is insufficient. The Identity document covers public discovery and signing keys; it does not describe Keycloak administration. QA does not publish the documentation.

## Recorded examples

On 2026-12-31 the nine example requests of the table were executed with "Try it out" in Swagger UI, against the nine services of the sealed candidate in the local stack. Each one returned 200. Enrichment, Deduplication and
Scraper used an ADMIN token, and Analytics and Organization the token of a user. A local proxy served the page and the gateway from one origin, so no CORS rule changed.

- The specifications describe 65 operations. All of them have a response schema, their security and their error codes.
- One defect was found and corrected: the document of Reports gave `radiusMeters` a default value. Swagger UI sent it without coordinates, and the API answered 400.
