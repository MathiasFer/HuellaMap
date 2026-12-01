# QA personal testing over SSM

This procedure temporarily runs the unvalidated QA candidate from workflow
run `46601118714` on the existing QA application instance. It is not an
approved QA release and is not eligible for PROD promotion.

| Binding | Value |
| --- | --- |
| Candidate release | `qa-ffe7ac37c5e5-46601118714` |
| Source commit | `ffe7ac37c5e52691fd9bb3336558df85d62ca35f` |
| Manifest status | `validated: false` |
| Identity image | `sha256:f42ed599a68fc517f2ac870a98d2d131bb407e8398578b33c21b275c8cda3724` |
| Reports image | `sha256:3b49bbd87ce0e0273a3d14e5571bc1873d80107fcd0f68596fc9f0dd02707f3b` |
| Frontend SHA-256 | `7a51e430c39e016cf6fea5f4c9bd183de16eec2bd2ca9dbfc8b2607b740f770c` |

The workflow's unit/functional gates, deployment, deployment health checks,
and 20-VU / 60-second load gate passed. The authenticated E2E gate stopped
before sending credentials because the public ALB origin has no HTTPS
listener. The candidate must remain unvalidated: do not create or update
`/huellamap/qa/app/releases/active`, do not mark the manifest validated, and
do not promote it to PROD. The standard promotion selector rejects
unvalidated manifests. An ASG replacement will therefore boot without this
temporary candidate until a new explicit personal-test deployment is run.

## Current personal-test deployment status

The candidate was restored through SSM to the existing app instance
`i-01868ef26e99dfe3a`; no EC2 instance, data volume, database contents, or
active/previous SSM release pointer was changed. The deployment script
confirmed both service containers healthy and synced the frontend using the
manifest SHA-256. Post-deployment checks confirmed:

- Keycloak issuer is the canonical QA issuer shown above.
- Reports Service `/actuator/health` is `UP`; startup logs show a PostgreSQL
  pool connection and Flyway reached the existing `reports` database.
- A read-only Kafka `ApiVersions` request from the app instance succeeded.
- The Groq enable flag and a non-empty API key are present in the protected
  runtime secret file; only booleans were inspected, never the key.
- The app instance role successfully ran `s3api head-bucket` against the
  private QA reports bucket. AWS Academy explicitly denied IAM policy
  inspection, so `s3:PutObject` is not independently verified; image upload
  remains an untested flow.
- Both application ports remain bound to `127.0.0.1`; the runtime secret file
  is mode `600`.
- Nginx config passed `nginx -t`; `/health` is `200`, the `/auth` redirect is
  relative, and HTTP `/auth` and `/api/reports` requests are `403`. Direct
  ALB checks with a forged `X-Forwarded-Proto: https` also returned `403`.
- The SSM active release parameter remains absent. The GitHub Actions run
  remains failed at its public-origin TLS preflight; local checks do not alter
  that result.

Registration, login, report creation, image upload, and Groq image analysis
have not yet been exercised in a browser. The Session Manager Plugin is not
installed on this computer, so open the tunnels after installing it below.

## Network and TLS boundaries

- The candidate's Keycloak and Reports containers bind only to EC2 loopback
  ports `8081` and `8082`.
- Nginx continues to serve the static frontend and `/health` through the ALB.
  `/auth` and `/api/reports` return `403` unless the ALB's
  `X-Forwarded-Proto` is `https`. The current HTTP-only origin therefore
  cannot accept public login, bearer-token, or report API traffic.
- Personal browser authentication uses a local HTTPS proxy bound only to
  `127.0.0.1:443`. After its local CA is trusted on this Windows computer,
  browser certificate verification remains enabled.
- The frontend runs at `http://localhost:5173`. Its callback is already
  allowed by the QA Keycloak client. Its API requests go through Vite's
  existing loopback proxy to the SSM tunnel on local port `8082`.
- The QA Keycloak issuer stays canonical:
  `https://matiasfernandezqa1.distribuidauce.org/auth/realms/huellamap`.
  The local hosts entry resolves that name to loopback; Caddy forwards only
  `/auth` to the Keycloak SSM tunnel. No Keycloak issuer, realm, callback,
  Security Group, ALB listener, or ACM setting is changed.
- SSM port-forward sessions use the Session Manager control channel; no
  inbound application ports are opened.
- This personal path does not satisfy or bypass the CI public-origin TLS
  preflight. The workflow and all quality gates remain unchanged.

## One-time Windows prerequisites

Run in PowerShell. The AWS account guard must print `485209667102`.

```powershell
aws sts get-caller-identity --profile huellamap-qa --region us-east-1
```

The Session Manager Plugin was not found on the implementation computer.
Install it from the official AWS installer in an elevated PowerShell window:

```powershell
$pluginInstaller = Join-Path $env:TEMP 'SessionManagerPluginSetup.exe'
Invoke-WebRequest `
  -Uri 'https://s3.amazonaws.com/session-manager-downloads/plugin/latest/windows/SessionManagerPluginSetup.exe' `
  -OutFile $pluginInstaller
Start-Process -FilePath $pluginInstaller -Verb RunAs -Wait
```

Open a new PowerShell window and verify:

```powershell
Get-Command session-manager-plugin
```

Install the loopback HTTPS proxy if Caddy is not already available:

```powershell
winget install --id CaddyServer.Caddy --exact --version 2.11.9 --source winget `
  --accept-source-agreements --accept-package-agreements
```

## Start the two SSM tunnels

Use two separate PowerShell windows and leave both sessions open. In each
window, confirm the account and rediscover the current healthy instance before
connecting if the ASG has changed. PowerShell variables are not shared between
windows:

```powershell
$appInstance = aws autoscaling describe-auto-scaling-groups `
  --auto-scaling-group-names huellamap-qa-asg `
  --profile huellamap-qa --region us-east-1 `
  --query 'AutoScalingGroups[0].Instances[?LifecycleState==`InService` && HealthStatus==`Healthy`].InstanceId | [0]' `
  --output text
if ($appInstance -notmatch '^i-[0-9a-f]+$') { throw 'No healthy QA app instance found.' }
$appInstance
```

Window 1: Keycloak EC2 loopback port `8081` to local port `8180`.

```powershell
aws ssm start-session --target $appInstance `
  --document-name AWS-StartPortForwardingSession `
  --parameters '{"portNumber":["8081"],"localPortNumber":["8180"]}' `
  --profile huellamap-qa --region us-east-1
```

Window 2: Reports EC2 loopback port `8082` to local port `8082`.

```powershell
aws ssm start-session --target $appInstance `
  --document-name AWS-StartPortForwardingSession `
  --parameters '{"portNumber":["8082"],"localPortNumber":["8082"]}' `
  --profile huellamap-qa --region us-east-1
```

## Start the trusted loopback HTTPS proxy

Add a temporary hosts entry from an elevated PowerShell window. The marker
allows cleanup to remove only this line:

```powershell
$hostsPath = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts'
$marker = '# HuellaMap QA personal testing'
$hostLine = "127.0.0.1 matiasfernandezqa1.distribuidauce.org $marker"
$hostsText = [IO.File]::ReadAllText($hostsPath)
if ($hostsText -notmatch [regex]::Escape($marker)) {
  [IO.File]::AppendAllText($hostsPath, "`r`n$hostLine`r`n", [Text.Encoding]::ASCII)
}
ipconfig /flushdns
```

From the repository root, validate and run the local proxy in a third
PowerShell window:

```powershell
caddy validate --config .\docs\qa-personal-testing.Caddyfile --adapter caddyfile
caddy run --config .\docs\qa-personal-testing.Caddyfile --adapter caddyfile
```

On its first run Caddy creates its internal CA. In an elevated PowerShell
window, trust that CA:

```powershell
caddy trust
```

If Caddy was already running before trust was installed, stop it with
`Ctrl+C` and run the `caddy run` command again. Confirm the QA hostname
resolves to `127.0.0.1` and the certificate is trusted; do not use
`--insecure`, `-k`, or browser certificate-warning overrides.

## Start the frontend

In another PowerShell window from the repository root:

```powershell
@'
VITE_OIDC_AUTHORITY=https://matiasfernandezqa1.distribuidauce.org/auth/realms/huellamap
VITE_OIDC_CLIENT_ID=huellamap-web
'@ | Set-Content -Path .\frontend\.env.local -Encoding ascii

Push-Location .\frontend
npm ci
npm run dev
```

Open `http://localhost:5173`. Verify discovery without sending credentials:

```powershell
(Invoke-RestMethod `
  'https://matiasfernandezqa1.distribuidauce.org/auth/realms/huellamap/.well-known/openid-configuration').issuer
```

It must return the canonical QA issuer above. The Vite proxy sends `/api`
requests to `127.0.0.1:8082`, which is forwarded through SSM to the
loopback-bound Reports Service. Registration and login use the existing
`http://localhost:5173/oidc/callback` client redirect; the token issuer remains
the QA issuer expected by Reports.

## Personal test flows

Use a synthetic test account and non-sensitive test image only:

1. Register and sign in from `http://localhost:5173`.
2. Load reports and the signed-in user's reports; these use the local Vite
   `/api` proxy and private SSM tunnel.
3. If desired, create a test report with a synthetic image. This writes a
   QA database row and an image object to the existing private QA S3 bucket.
4. If desired, test image analysis using a non-sensitive image. This sends
   the sanitized image to Groq using the Reports Service's server-side
   SecureString; no Groq key belongs in `.env.local` or a `VITE_*` setting.
   The integration is not exercised automatically here to avoid sending
   credentials or image data to a third party.

These are personal-test results only. They do not update the official QA
release pointer and do not count as authenticated E2E gate results. The
public-origin TLS preflight remains a failure until real origin TLS is
configured.

## Cleanup

1. Stop Vite and Caddy with `Ctrl+C`.
2. Stop each `aws ssm start-session` with `Ctrl+C`; this terminates the
   private forwarding sessions.
3. In an elevated PowerShell window, remove only the marked hosts entry:

   ```powershell
   $hostsPath = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts'
   $marker = '# HuellaMap QA personal testing'
   $lines = [IO.File]::ReadAllLines($hostsPath)
   $remaining = @($lines | Where-Object { $_ -notmatch [regex]::Escape($marker) })
   [IO.File]::WriteAllLines($hostsPath, $remaining, [Text.Encoding]::ASCII)
   ipconfig /flushdns
   ```

4. Remove the ignored local frontend settings:

   ```powershell
   Remove-Item .\frontend\.env.local -ErrorAction SilentlyContinue
   Pop-Location
   ```

5. To remove Caddy's local root from Windows trust stores, run this from an
   elevated PowerShell window only if the Caddy internal CA is not used by
   another local project:

   ```powershell
   caddy untrust
   ```

6. If Caddy was installed only for this procedure, optionally remove it:

   ```powershell
   winget uninstall --id CaddyServer.Caddy --exact
   ```

The QA containers remain on the existing app instance until it is replaced
or another release is deployed. The candidate remains unapproved and no SSM
active/previous release pointer is created by this procedure.
