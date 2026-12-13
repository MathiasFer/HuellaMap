# HM-36 QA Reports HTTP API pilot

The optional module is QA-only and null by default. The explicit QA overlay
enables the pilot on the default execute-api HTTPS endpoint. Keep the overlay
in QA plans while the pilot is active. It does not change DNS, the university
hostname, Cloudflare, the existing ALB listeners or the application ASG.
The ECS pilot remains parked.

The HTTP API uses the existing VPC Link with ENIs in the two isolated
subnets. The integration targets a separate internal ALB in the same private
subnets. The link group permits TCP 443 only to the internal ALB group.
The ALB accepts 443 only from the link and forwards TCP 8080 only to the
application group. Its certificate and verified SNI use the canonical QA
hostname. The original request path replaces the integration path to strip
the named stage. The existing ASG registers its instance with both its
public target group and the new internal target group. Neither ALB points
back at API Gateway. The public ALB remains in place. The default execute-api
hostname is for the controlled test only.

Three public GET routes cover listing, report detail and eligible public
photo URLs. Six explicit protected routes require the Keycloak JWT
authorizer, the reports-service audience and profile scope. The existing
realm maps the Reports audience to access tokens. Reports still validates
JWTs and owns role checks, ownership and photo policy. Gateway does not
publish account, admin, n8n, geocoding or OIDC endpoints. No CORS policy or
frontend cutover is included. The existing direct QA endpoint remains
available, so stage throttling applies only to pilot requests.

The stage rate is 5 requests per second and the burst is 10. These limits
are best effort and configurable. Access logs retain seven days of request
ID, route template, status, integration status and response size. They omit
Authorization headers, payloads, concrete object identifiers and query values.

HTTP API allows 10 MB payloads and a 30-second integration timeout. Reports
currently declares a 5 MB file and 6 MB multipart request limit. Its Groq
total timeout defaults to 20 seconds, leaving 10 seconds for forwarding and
application overhead. Larger requests consume metered 512 KB increments.
A burst or slow upload can still time out. Budget for API requests, CloudWatch
logs, existing ALB consumption and any data transfer. The internal ALB base rate is approximately USD 0.0225 per hour, plus LCUs. The first HTTP API
pricing tier in us-east-1 is approximately USD 1 per million metered
requests before credits or other charges.

## Plan and rollback

From the repository root, load the QA Academy profile and verify account
485209667102 before initializing the QA platform backend. Follow the QA
backend setup in [the QA pilot runbook](../infrastructure/terraform/environments/qa/reports-ecs-pilot.md).

```powershell
$q = (Resolve-Path infrastructure/terraform/environments/qa).Path
$env:TF_DATA_DIR = Join-Path $q '.terraform'
$s = '-chdir=infrastructure/terraform/stacks/platform'
terraform $s plan -input=false "-var-file=$q/env.tfvars" "-var-file=$q/reports-http-api.tfvars.example" '-target=module.reports_http_api' '-target=module.compute.aws_autoscaling_group.this' "-out=$q/hm36-http-api-only.tfplan"
terraform $s show "$q/hm36-http-api-only.tfplan"
```

For rollback, generate an independent plan with base QA env.tfvars only:

```powershell
terraform $s plan -input=false "-var-file=$q/env.tfvars" '-target=module.reports_http_api' '-target=module.compute.aws_autoscaling_group.this' "-out=$q/hm36-http-api-rollback.tfplan"
terraform $s show "$q/hm36-http-api-rollback.tfplan"
# Confirm only pilot resource deletions and one ASG update that detaches the private target group.
terraform $s apply -input=false "$q/hm36-http-api-rollback.tfplan"
```

After the reviewed rollback, verify the existing ASG still registers with its public target group and the API and VPC
Link are absent and the canonical QA endpoint still works. An optional
log export requires approved handling and is outside this pilot. Do not
destroy the platform, ECS module or shared resources.

## Initial QA results (Block 4B)

The targeted apply created 17 resources, changed none and destroyed none.
HTTP API e7do992yti, the Keycloak JWT authorizer, nine routes, the stage and
its CloudWatch log delivery were created. VPC Link 1bkdmc reached AVAILABLE
in 2 minutes 7 seconds. This is direct evidence that the Academy session
could create these resources. A subsequent targeted plan with the overlay
reported no changes. An unapplied rollback plan contained exactly 17
pilot-only deletions.

The public listing through the gateway returned 503. CloudWatch attributed
it to INTEGRATION_NETWORK_FAILURE before receiving an origin response.
Both existing ALB nodes returned 200 with successful certificate verification
when called at their private addresses from the QA instance. Two temporary
TCP 443 egress rules for those exact private addresses did not change the
gateway response and were removed. The original access log format was
restored after anonymous troubleshooting. No IAM denial was observed in the
provisioning operations. The network failure itself remains unexplained.

The gateway returned 401 for anonymous protected reads and writes, 404 for
the unknown stage-prefixed path, n8n and administrative routes, and 429 for
7 of 24 burst requests. The other 17 encountered the network failure.
Both disposable accounts obtained access tokens through Keycloak PKCE.
Their valid access tokens reached the integration and encountered 503.
A signed Keycloak ID token with a different audience and a token whose issuer
claim was changed without a new signature both returned 401. The latter is
a combined issuer/signature test. An oversized authenticated upload returned
413 at the gateway. The small synthetic multipart image returned 503 and
did not validate Reports upload processing or Groq inference.

The direct QA application returned HTTP 200, the original app target
remained healthy on ASG Launch Template version 5, and ECS stayed parked.
Keep application traffic on the existing QA path pending resolution of the
VPC Link data-plane failure. No DNS or Cloudflare change was made.

The follow-up request after natural access token expiry and both disposable
session logout calls failed to resolve their hostnames from the test runner.
A later credential-free health probe again reached both hosts. The runner
kept its credentials and tokens in memory and did not retain them. Expired
token rejection and logout are therefore unverified for this run. The two
disposable registrations may remain in QA. No report records were created.

## Private origin correction (Block 4C)

The live HTTP_PROXY used the intended listener ARN, VPC Link V2 connection,
deployed routes and verified server name. ACM SAN, certificate chain and
expiry checks passed. The VPC Link ENIs reside in the private route table
with only the VPC local route. The internet-facing ALB is in the two public
subnets. The default NACL allowed both directions and ephemeral ports;
security groups already allowed the intended 443 path. No ALB access or
connection logs were enabled. Gateway logs correlated probe
IFLymjgwIAMEJWg= to INTEGRATION_NETWORK_FAILURE at 9,003 ms, with no
integration status from the origin.

A restricted fixed response on the existing HTTPS listener returned the
marker by direct HTTPS but returned 503 through the VPC Link. A synthetic
HTTP listener on the same ALB also returned 503 with no credentials and
only VPC Link ingress. With an internal ALB in the isolated subnets, the
same VPC Link, ACM certificate, listener port and TLS policy returned its
fixed 200 marker three times. The observed failing topology is the
isolated VPC Link paired with the existing internet-facing ALB. AWS's
specific internal failure mechanism was not exposed.

The read-only AWS Support automation execution
25e909ae-7693-470d-a8b2-ba203c21bc6a classified the combination as
problematic and verified the TLS certificate. Its final report failed with
a string/dictionary processing error. Academy denied tiros:CreateQuery
for Reachability Analyzer and the temporary path was deleted. Flow Logs
were delivered from the scoped ENI experiment, including NODATA intervals
during the failing probes, and did not establish a packet-level root cause.
The private diagnostic bucket and its flow logs were removed. Both
diagnostic listeners/rules, temporary gateway routes/integrations and added
security group rules were removed. The original stage log format was restored.

The reviewed correction plan keeps the existing link and public listener
and adds the internal origin. The only existing compute update appends
the new target group to the same ASG. No instance refresh is configured.
Keep the explicit QA overlay in any plan that should retain this pilot.
Do not apply saved plans from the original public-origin design.

### Corrected deployment and validation

The scoped apply completed in 172 seconds with seven additions, three
in-place updates and no deletions. The same EC2 instance remained healthy
on both target groups. The VPC Link was preserved and the synthetic ECS
service remained at zero. The corrected plan with the overlay reported no
changes in scope. The full QA plan had no managed actions and only an
unapplied data_public_ip output refresh. Terraform fmt and validate passed,
as did all four mocked module tests.

Direct QA and paginated gateway listing returned 200. An unknown report
returned the backend 404 problem response. The doubled stage, admin and
n8n paths returned gateway 404. Anonymous protected reads and writes
returned 401. A burst yielded 19 responses with 200 and five with 429.
Both Keycloak users obtained verified access tokens by PKCE and received
200 from /mine. A signed ID token with an audience other than
reports-service and an access token with a modified signature each
returned 401. The multipart test created a synthetic report and image
with 201. The non-owner edit and private image read returned 403; the
owner edit, exact image retrieval and report closure returned 200.
The closed synthetic record remains for evidence.

The current Reports release is independent of this change. Its previously
identified missing geocoding controller was not installed by this pilot.
No Groq inference or later Reports feature was promoted. The reviewed
rollback contains 24 pilot-only deletions plus the in-place ASG update
that detaches the internal target group and retains the public target group.

### Live token expiry and cleanup

Read-only QA realm metadata showed access_token_lifespan = 900 seconds.
The desktop client had no access.token.lifespan override. The repository
realm import currently specifies 300 seconds. No realm or client settings
were changed. The live disposable access token returned HTTP 401 after
its signed exp timestamp. The same token had returned HTTP 200 beforehand.

The one-off probe scheduled its negative assertion five seconds after exp.
It reported about 890 seconds remaining once the earlier checks finished.
The 35-second HTTP timeout applied per request and did not cap the process.
DNS retries and logout checks could therefore extend the run beyond the
realm's 15-minute lifetime. For a bounded rerun, keep a disposable signed
token in memory while independent checks run, then admit the expiry check
only when exp is at most 30 seconds away. Set one absolute 60-second
deadline for the check, including DNS and response. Test the same token
before and after exp. Keep logout as a separate bounded cleanup step.
The completed QA expiry check was not rerun.

Both new disposable sessions logged out and their refresh tokens were
rejected. Both matching disposable accounts were removed through the
Keycloak admin API and each deletion was verified by HTTP 404. The
synthetic report was closed through Reports. The tested API does not offer
hard deletion, so the closed synthetic record remains. A final direct QA
HTTPS health check and gateway Reports request both returned HTTP 200.
