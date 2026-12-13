# Reports photo integration validation

Run these checks from the repository root against the default local Docker Compose stack.
The browser scenario provisions disposable Keycloak users through the existing PKCE helper,
creates labeled test reports, and closes those reports after the test. It requires Chromium,
Python, OpenSSL on PATH, and the default local ports 5173, 8181, 8282, 8333, and 49152.

```powershell
docker compose up -d --build
npx.cmd nx run-many -p frontend -t test lint build --skip-nx-cache
npx.cmd nx run reports-service:test --skip-nx-cache
npx.cmd nx run reports-service:test-e2e --skip-nx-cache
py -m pip install playwright==1.57.0
py -m playwright install chromium
# If OpenSSL is unavailable and Git for Windows is installed in its default location:
# $env:Path = "C:\Program Files\Git\mingw64\bin;$env:Path"
py tests/e2e/test_report_photos_browser.py
```

Run the API E2E and browser test sequentially so the local callback port is free.
The browser test is a local automated test. It is separate from the existing pipeline gates.

## Local load checks

Run the existing load test and the mixed list/signing test separately. For the mixed
test, use the IDs of a disposable local report with an opted-in image and enough
remaining publication time. Keep signed URL values, tokens and credentials out of reports.

```powershell
Get-Content -Raw tests/load/reports-api.js |
  docker run --rm --network huellamap-local_default -i grafana/k6:0.54.0 run --quiet -e BASE_URL=http://reports-service:8080 -
Get-Content -Raw tests/load/public-report-photos.js |
  docker run --rm --network huellamap-local_default -i grafana/k6:0.54.0 run --quiet -e BASE_URL=http://reports-service:8080 -e REPORT_ID=replace-with-report-uuid -e IMAGE_ID=replace-with-image-uuid -
```

The mixed scenario sends two parallel requests per iteration for 20 seconds at 40
iterations/second. It records separate list and signing percentiles, checks the lifetime
in the returned signature, and requires zero dropped iterations.

## QA boundaries

Keep the S3 bucket private and use the regional HTTPS endpoint with the Reports
execution role. Check the same browser delivery and expiration behavior in QA with
AWS S3. Keep signature query strings out of application, proxy and observability logs.

Historical photos remain private. Closing a report stops new signatures, while URLs
already issued can remain valid until expiration. Creation accepts one photo. Changes
to geolocation belong to a later task.
