# HM-45 university domain and certificate operations

## Decision and observed QA state

HM-45 remains open for operational acceptance. On 2026-12-12, public DNS and verified TLS were checked from outside AWS. AWS read-only inventory was scoped to the approved QA account and us-east-1. The university hostname remains mandatory. The working QA hostname is preserved as the operational baseline while the university origin is unresolved.

| Surface | Confirmed on 2026-12-12 | Implication |
|---|---|---|
| University DNS | `matiasfernandezqa1.distribuidauce.org` returned Cloudflare A and AAAA answers. The parent publishes `jade.ns.cloudflare.com` and `lakas.ns.cloudflare.com`. No separate child NS or public CNAME was observed. | Cloudflare proxy responses mask the configured origin. No university DNS or Cloudflare administration permission was established. |
| University client edge | Verified TLS 1.2 and hostname. HTTPS landing and health returned 200. HTTP landing returned 200 with no redirect. HTTPS public Reports and OIDC discovery each returned 403. | Edge TLS is working. Host routing, redirected HTTP and secure application ingress do not pass acceptance. HM-35 previously proved an HTTP origin hop using distinct ALB listener markers. HM-45 did not repeat that live mutation. |
| University direct ALB control | Connecting to the public ALB with university SNI failed verified hostname matching. | An edge certificate cannot serve as proof of valid origin TLS. |
| Existing QA | `qa.huellamap.dynv6.net` resolves via CNAME to `huellamap-qa-alb-90331835.us-east-1.elb.amazonaws.com`. HTTPS health returned 200. The HTTP landing also returned 200 without a redirect during this observation. OIDC discovery returned the existing QA issuer and matching JWKS. | Preserve the public hostname, issuer, redirects and sessions. |
| API Gateway | The existing execute-api domain serves stage `/pilot`. Public Reports returned 200. The account returned no custom domains and no Route 53 hosted zones. Reports routes were present and Search and Analytics routes were absent. | Keep the current execute-api mapping and HM-44 opt-in delivery. The integration is a VPC Link with TLS SNI `qa.huellamap.dynv6.net` and stage prefix removal. |
| ALBs | Both HTTPS listeners defaulted to the issued QA ACM certificate and used `ELBSecurityPolicy-TLS13-1-2-2021-06`. | The private HTTPS listener configuration was verified through AWS metadata. It was not directly probed from the workstation. |

The proposed university topology uses verified HTTPS from Cloudflare to the existing public ALB for frontend and authentication. Keep API Gateway on its current execute-api hostname, with the internal HTTPS ALB and existing verified SNI. No new hostname for a custom API domain has been delegated or approved. PROD remains unverified and independent, with no new records, certificates or routes in this change. [HM-36 evidence](hm-36-sprint-2-handoff.md) [HM-35 transport evidence](hm-35-university-origin.md) [HM-44 gateway](hm-44-gateway-integration.md)

## DNS matrix and conditional university request

| Owner | Name | Record or control | Value and status |
|---|---|---|---|
| QA DNS custodian | `qa.huellamap.dynv6.net` | Existing CNAME | `huellamap-qa-alb-90331835.us-east-1.elb.amazonaws.com` |
| QA DNS custodian | `_3e05453e528e6e13fe064f3008ac1c75.qa.huellamap.dynv6.net` | Existing ACM CNAME | `_89efcf00dd52c46d3deeda8de727f739.wzccmgtwzk.acm-validations.aws.` Keep present for renewal. |
| University DNS administrator | `matiasfernandezqa1.distribuidauce.org` | Proxied CNAME origin if approved | Proposed confirmed ALB target `huellamap-qa-alb-90331835.us-east-1.elb.amazonaws.com`. Confirm the current origin privately with the zone owner before requesting a change. |
| University DNS administrator | University ACM validation name | DNS-only CNAME | The timed-out request advertised `_628ec6b0fbb35009e69f6ff9c58635b0.matiasfernandezqa1.distribuidauce.org.` to `_87fdc32b317a7933904906a97d988f64.wzccmgtwzk.acm-validations.aws.`. Public resolution returned NXDOMAIN. These values are historical. Obtain the exact active record from an independently approved fresh ACM request before submitting it. |
| University Cloudflare administrator | University hostname | Origin SSL and redirect | After the origin presents a valid university certificate, enable hostname-scoped verified HTTPS to origin and HTTP-to-HTTPS redirect. Keep scope limited to the university QA hostname. |
| Future custom API and PROD | Unresolved | No change | Require independently approved names, DNS authority and certificate ownership before proposing records. |

This is an unsent request for a future approved window. Ask the university administrator to confirm their hostname-specific origin and whether they can place the active ACM DNS-only CNAME. After public validation and verified origin readiness, ask them to enable strict origin TLS and a redirect for this hostname. Verify the exact CNAME on the authoritative nameservers and a public resolver, then confirm ACM issuance, direct ALB SNI, client HTTPS and the redirect. If administrator intervention remains unavailable, stop at the working QA baseline. No evidence establishes the issue's zero-administrator-action criterion. [ACM DNS validation](https://docs.aws.amazon.com/acm/latest/userguide/dns-validation.html) [Cloudflare SSL modes](https://developers.cloudflare.com/ssl/origin-configuration/ssl-modes/)

## Certificate inventory

All observed expirations below are UTC. Service-specific leaves and CA bundles require an authorized private-vantage check. Provisioning lifetimes are recorded separately from live expiry.

| Certificate and coverage | Issuer and observed expiry | Owner, dependency and rotation |
|---|---|---|
| University edge, university hostname | Cloudflare-served issuer WE1. Verified, 2027-02-28 14:38:22 UTC. | University Cloudflare owner. Verify edge renewal using an external client and escalate only through the approved owner. |
| University ALB origin certificate | Amazon ACM request in `VALIDATION_TIMED_OUT`. No issued leaf or expiry. | University DNS owner and QA platform operator. Requires active validation CNAME and certificate attachment approval. |
| QA public and internal ALB, existing QA hostname | Amazon RSA 2048 M04. Issued and eligible, 2027-06-16 23:59:59 UTC. | QA platform and QA DNS custodians. Preserve verified public CNAME and associations so ACM can renew. Verify both listeners after renewal. |
| Regional execute-api hostname | Amazon RSA 2048 S21. Verified, 2027-04-08 04:59:04 UTC. | AWS-managed service certificate. Monitor externally. No customer key or custom-domain mapping. |
| Reports broker mTLS | Dedicated private CAs. Live expiries unverified. Provisioner uses 30-day server leaves and 90-day CAs. | QA platform and Reports operators. Verify the server DNS SAN and each node, client workload URI and both chain directions. Running client CSR leaves have at most 24 hours and renew inside six hours remaining. Check fresh-task bootstrap, issuer CA and both servers independently. |
| Private n8n TLS proxy | HuellaMap QA n8n private CA. Live expiries unverified. Script uses a 365-day IP SAN server leaf and a five-year CA. | QA automation operator. Probe using the approved CA and IP SAN. Preserve the CA when rotating its server leaf. A CA change requires reviewed overlapping trust. |
| RDS | AWS RDS regional trust bundle. Live leaf expiry outside this workstation's reach. | QA database operator. Preserve verify-full, validated regional trust and service-specific database roles. |

Keep renewal and broker keys in their existing restricted stores and protected host mounts, with access limited to the issuing component. Diagnostics read public certificates, metadata, or handshakes only. [ACM managed renewal](https://docs.aws.amazon.com/acm/latest/userguide/managed-renewal.html)

## Monitoring, renewal and rollback

Run from a trusted external host or from an already approved private-vantage host, as applicable. Schedule daily checks with a 31-day threshold to allow one polling interval before the required 30-day notice. Exit 0 means verified and outside the configured warning window. Exit 1 means verified but close to expiry. Exit 2 means the endpoint could not be verified, including expired, mismatched or untrusted certificates. Route nonzero results to the approved QA channel and record delivery. Use a shorter policy for short-lived client leaves and an alert on failed renewal or a bootstrap too near expiry.

```powershell
python scripts/check-tls-expiry.py matiasfernandezqa1.distribuidauce.org --minimum-days 31 --tls12-only
python scripts/check-tls-expiry.py qa.huellamap.dynv6.net --minimum-days 31
python scripts/check-tls-expiry.py e7do992yti.execute-api.us-east-1.amazonaws.com --minimum-days 31 --tls12-only
python scripts/check-tls-expiry.py $ExpectedHost --connect-host $OriginDns --ca-file $ApprovedPublicCa --port $TlsPort
```

The alternate connect host retains the verified hostname and SNI. The last example is for authorized private server checks and still requires network reachability. A broker that requires client mTLS must be checked via its existing authorized workload probe and public certificate metadata. Before rotating, collect `openssl x509 -in PUBLIC_CERT.pem -noout -subject -issuer -dates -ext subjectAltName` for both server leaves and each public CA. Use only the public certificate from a restricted mount. Never print or export keys or client PKCS#12 files.

- **ACM and public routes**. Check DNS validation and associations ahead of renewal. Recheck TLS 1.2, hostname and expiry on both edge and origin after renewal. If a later approved cutover fails, restore the prior ALB certificate and public release and leave the previous listener associations available until accepted.
- **Reports mTLS**. Schedule CA, server, and bootstrap rotations separately from the automatic task CSR renewal. Reuse the existing approved deployment mechanism with staged trust where a chain changes. Verify a fresh task can bootstrap. Replace one intermediary at a time, verify exact synthetic object reads through that intermediary and the NLB, and only then advance the other node. On failure, restore the previous valid matching key pair and trusted bundle as one generation. Retain previous trusted material only during an approved overlap. Check both leaf and CA dates before scheduling. [Reports broker operations](hm-36-s3-fargate-access.md)
- **n8n**. Keep the proxy private. Stage and verify the new IP SAN leaf with the existing CA, health-check and reload using the approved proxy procedure. Roll back the matching previous pair if validation fails. If rotating the CA, distribute overlapping public trust to Reports first and verify both chains. Keep delivery paused pending its separate approval. [Private n8n operations](hm-36-private-n8n-qa.md)
- **Hostname change**. Keep the staged QA profile inert until HTTPS origin is proven. Preserve existing OIDC clients, PKCE, JWT rules and native Android and Windows callbacks. Reconcile exact web origins, callbacks and logout URLs before any opt-in. Test discovery issuer, JWKS, authorized CORS and disposable sessions only over verified transport. If cutover fails, revert frontend, issuer/runtime settings, web client settings and routing together. Never enable the insecure-origin exception. [Staged QA profile](../infrastructure/terraform/environments/qa/university-origin.staged.json)

## Validation and remaining acceptance

- Public probe verified university edge, QA and execute-api with TLS 1.2. The direct university SNI test failed as expected. HTTP redirect, Reports and OIDC failed the university acceptance.
- A simulated 90-day warning for the public university certificate returned exit 1 while preserving TLS verification. An isolated OpenSSL rehearsal replaced a short-lived loopback leaf, verified TLS 1.2, and rejected the old trust and wrong hostname. The three-test suite completed in under one second. No live certificate was issued or replaced.
- The 7 static Keycloak tests passed, including access-token-only audiences and unchanged native callbacks. Search and Analytics remain opt-in. The university configuration remains staged in QA only.
- AWS metadata was read with verified QA identity. Required operations for a repeat are STS caller identity, ACM list and describe, ELB load balancer and listener descriptions, API Gateway GET on APIs, stages, integrations, routes and custom domains, Route 53 hosted-zone listing, and CloudWatch/EventBridge list or describe. No decrypted parameters, private keys or tokens are required.
- HM-37 should schedule the read-only checks, connect an approved channel, verify a delivered test alert and retain sanitized output. Confirm certificate expiry from inside QA for the broker, n8n and RDS before closing the internal lifecycle record. No AWS/CertificateManager metric alarm or ACM event rule was found on the inspected default regional bus. External monitoring was not audited. No alert subscription or delivery was configured by this change.
- Terraform changes are unnecessary for this stage. The working stack, ACM bindings and staged profile already exist. No custom mapping, Route 53 zone or certificate request is added. Keep QA and PROD isolated.
