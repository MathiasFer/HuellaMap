# HM-49 — Android APK and Windows EXE

Both packages wrap the same React build as the web app (`frontend/`). Nothing is forked: a
platform flag (`VITE_PLATFORM`) and a per-target JSON file choose the API origin, the Keycloak
client and the redirect URIs at build time.

| | Android | Windows |
|---|---|---|
| Shell | Capacitor 9.2 (`apps/android`) | Electron 45.7 + electron-builder 26.18 NSIS (`apps/desktop`) |
| Package | `com.huellamap.app` 0.1.0 (versionCode 1), minSdk 26, target/compile SDK 37 | `HuellaMap-Setup-0.1.0-x64.exe`, per-user, `com.huellamap.desktop` |
| UI origin | `https://localhost` (bundled files) | `app://huellamap` (bundled files, CSP `default-src 'self'`) |
| HTTP | `CapacitorHttp`: Android's network stack, system trust anchors only | Main process forwards `/api/*` and the Keycloak back-channel with `net.fetch` (Chromium stack) |
| Keycloak client | `huellamap-android` | `huellamap-desktop` |
| Redirect | `com.huellamap.app://auth/callback` (logout `…/auth/logout`) | `http://127.0.0.1:49152/oauth/callback` (logout `…/oauth/logout`) |
| Target | QA, `https://qa.huellamap.dynv6.net` | QA, same hostname |
| Signing | Android debug key only | Unsigned |

## Security decisions

- **Sign-in** follows RFC 8252: Authorization Code + PKCE S256 in the system browser (Custom
  Tabs on Android, the default browser on Windows). The app never shows a Keycloak password page
  and never holds a client secret. The PKCE request is kept in `localStorage` on native builds
  (a system-browser round trip can recreate the WebView); tokens stay in `sessionStorage`.
- **TLS is never relaxed.** Android: `usesCleartextTraffic=false` and a network security config
  with system trust anchors only, `allowMixedContent=false`. Windows: no `certificate-error`
  handler and no `setCertificateVerifyProc`, so Chromium rejects invalid certificates; a TLS
  failure becomes a 502 in the app.
- **Windows forwarding is an allowlist** (`apps/desktop/src/routing.cjs`): `/api/*`, the realm's
  discovery document and `token`, `certs`, `userinfo` and `revoke`. Login pages and the account
  console open in the browser. Only `https:` links leave the app; `file:`, `javascript:` and
  plain `http:` are dropped. The window is `contextIsolation`, `sandbox`, no `nodeIntegration`,
  no menu, single instance, and only the app origin may request geolocation.
- **The loopback listener** binds `127.0.0.1:49152` only while a browser sign-in or sign-out is
  pending (10-minute limit) and answers just the two registered paths.
- **Android data:** `allowBackup=false` and data-extraction rules exclude everything, so tokens
  and the PKCE state are not copied to cloud backups or device transfers.
- **Build configuration** (`apps/build-web.mjs`) only accepts `VITE_*` string values, rejects
  names that look like secrets and rejects `http://` except the desktop loopback redirect.

## Build

Prerequisites: Node 24, `npm ci --prefix frontend`. Android also needs JDK 21 and the Android SDK
(`ANDROID_HOME`; AGP downloads platform 37 on first build).

```sh
# Android, debug APK for QA
npm ci --prefix apps/android
cd apps/android && npm run apk:debug
# -> apps/android/android/app/build/outputs/apk/debug/app-debug.apk

# Windows, unsigned NSIS installer for QA
npm ci --prefix apps/desktop
cd apps/desktop && npm test && npm run dist:win
# -> apps/desktop/dist/HuellaMap-Setup-0.1.0-x64.exe
```

`apps/android/www`, `apps/desktop/build` and `apps/desktop/dist` are build output and are
ignored. The Gradle wrapper jar matches Gradle's published checksum, and the distribution is
pinned with `distributionSha256Sum`.

The `Native packages` workflow (`.github/workflows/native-packages.yml`) builds both on pull
requests that touch `apps/**` or `frontend/**` and uploads them with `SHA256SUMS.txt`. It is not a
required check, uses no secrets and deploys nothing. Artifacts are never committed: filenames,
versions, source commit and SHA-256 of each build are recorded in the pull request and in #74.

## Smoke tests (real packages, against QA)

```sh
# Android emulator or device with a debug build (uses the WebView DevTools socket)
python tests/native/android_smoke.py --serial emulator-5584 \
  --apk apps/android/android/app/build/outputs/apk/debug/app-debug.apk

# Windows: silent per-user install, run, uninstall
python tests/native/windows_smoke.py --installer apps/desktop/dist/HuellaMap-Setup-0.1.0-x64.exe
```

They check install, startup, the public listing and a report detail from QA, the PKCE request
(client, redirect, S256), that the redirect returns to the app (Keycloak then rejects the dummy
code), the Android location prompt and, on Android, that wrong-host, expired and self-signed
certificates are rejected. On Windows the same three hosts were checked with Electron 45.7.0's
`net.fetch` (the call the app forwards through): `ERR_CERT_COMMON_NAME_INVALID`,
`ERR_CERT_DATE_INVALID` and `ERR_CERT_AUTHORITY_INVALID`. Windows sets `HUELLAMAP_CAPTURE_EXTERNAL_URLS=1` so the authorization
URL is printed instead of opening a browser.

## Files (HM-73)

Templates and exports are saved as a normal download on Windows. Android's WebView has no downloads, so the app writes the file to its cache
and opens the share sheet (`@capacitor/filesystem`, `@capacitor/share`); neither plugin adds a permission.

Checked on 2026-12-30 against local services over HTTP, with real Keycloak tokens placed in the session: navigation by role, a CSV batch, an
export and the rejection of an external candidate, in Electron and on an Android 14 emulator. **Not checked:** the native sign-in with the
Organization scope, the installer and the unmodified APK with these screens, HTTPS, QA, and physical devices.

## Not done, and why

- **A complete sign-in** needs a QA account; none is available to automation, so token exchange
  and authenticated screens are not verified on either platform.
- **Release signing.** No production keystore or code-signing certificate exists. The APK is
  debug-signed and the EXE is unsigned (SmartScreen will warn). `npm run apk:release-unsigned`
  produces an unsigned release APK for whoever holds the key. Neither package is
  distribution-ready.
- **Physical devices.** Android was tested on an emulator (Android 14, API 34, Google APIs
  x86_64), not on hardware; Windows on Windows 11 only.
- **Search and Analytics in QA** are not routed by the QA host: it answers `/api/search` and
  `/api/analytics` with the SPA page. The apps detect this and show the existing Reports fallback
  and the "not available in this environment" state. When the services are exposed, set
  `VITE_SEARCH_API_BASE_URL`/`VITE_ANALYTICS_API_BASE_URL`/`VITE_MAP_API_BASE_URL`/
  `VITE_ORGANIZATION_API_BASE_URL` (Android) or
  `searchBaseUrl`/`analyticsBaseUrl`/`mapBaseUrl`/`organizationBaseUrl` (Windows) in the target config.
- **Analytics scope in QA.** The QA realm answers `invalid_scope` for
  `analytics-service-audience`; it must be reconciled before analytics sign-in works there.
- **Icons** are the Capacitor and Electron defaults.
