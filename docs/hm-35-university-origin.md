# HM-35 QA recovery and university origin

## Recovery record

The QA ASG had desired capacity 1 and no targets. Past launches in both availability zones
ended with Client.InternalError. RunInstances and the inspected KMS operations succeeded;
the AMI, instance profile, subnet address availability and instance type offerings were checked.
The historical launch failure was not attributed to a specific root cause.

Recovery launched instance i-0a1006538af4ec3e4 in us-east-1a with QA launch template version 4,
then attached it to the existing ASG. After cloud-init loaded the approved active QA release and
the target passed health checks, desired capacity returned to 1 and temporary scale-in protection
was removed. PostgreSQL, Kafka, Elasticsearch, the encrypted data volume and the ALB were retained.
No Terraform apply was needed for recovery.

## Origin evidence and remaining constraints

Temporary fixed responses on ALB ports 80 and 443 returned different markers. Direct controls
matched their respective listeners. Both public HTTP and HTTPS requests for
matiasfernandezqa1.distribuidauce.org returned the port-80 marker. The test rules were removed.
This proves an HTTP origin hop for the observed route even when client TLS succeeds. It does not
identify the exact Cloudflare dashboard setting. Issuing or attaching a certificate cannot change
the transport used by Cloudflare.

After recovery, the university landing page and /health returned 200. Reports and OIDC returned 403
under the transport guard. An HTTPS control directly against the QA ALB returned JSON from Reports
and OIDC. Geocoding had fallen through to the SPA with HTML. The repository Nginx change sends
/api/geocoding/ to Reports under the same HTTPS-origin guard. A future reviewed rollout is required
to put that change on the running instance.

## Staged university profile

[The QA profile](../infrastructure/terraform/environments/qa/university-origin.staged.json)
is an explicit set of proposed values. The file is intentionally not loaded by Terraform,
application startup, or CI. Existing QA settings remain the deployment baseline until a
verified secure origin or a separately approved, isolated demonstration is available.

For a secure cutover, update the QA release public URL and all pipeline health, load, origin
TLS and E2E endpoints as one promotion. The frontend uses its same-origin configuration;
the profile also supplies an explicit browser build override if needed. Validate discovery
issuer and the JWKS endpoint from both the client network and the Reports workload. The staged
JWKS is the canonical URL. An internal override is possible only after it is verified to serve
the same realm keys through an authorized trusted route.

Update the existing Keycloak and Reports runtime bundles with the non-secret fields only,
preserving credentials. Before changing the live realm, record the web client's current
redirects, web origins and post-logout redirects and add the exact university values. Startup
realm import does not update an existing realm. Keep the native callbacks, PKCE, token rotation,
audience, roles, ownership and Spanish localization. Keep the existing database, volume and
realm users. The existing hostname provisioning script is not a university cutover tool.

Verify public pages, geocoding JSON, published photos, anonymous isolation, discovery and redirects
before authenticated E2E. Test private photo access, protected API and session renewal only once
the trusted origin transport is verified or the isolated demo exception is explicitly approved.

## HM-36 isolated academic demonstration design

Use the mandatory university hostname and existing edge route, with a dedicated QA target
group and isolated task services. Review ECS/Fargate compatibility in HM-36. Do not connect
demo tasks to the existing realm, database, buckets, topics, signing keys or secret bundles.
Use separate credentials, synthetic reports and photos, and disposable accounts. The demo
still exposes its synthetic traffic to interception on the HTTP origin hop.

Require a reviewed QA-only opt-in defaulting to off, with an explicit plan guard rejecting
activation in PROD. Scope the ALB port-80 ingress to Cloudflare network ranges, match the
mandatory host, and restrict task ingress to the ALB security group. Network restrictions are
not cryptographic origin authentication. At the trusted demo proxy, discard client-supplied
forwarding headers and set the configured public host and scheme from the approved route.
Keep administrative and data-plane ports private. Preserve JWT and authorization policies.
Never send actual QA credentials or real user sessions through the demo. HM-35 does not
implement or enable this exception.

## Rollback

For a later secure hostname cutover, retain the previous approved release, runtime bundle
versions, Keycloak web client settings, and the existing ALB certificate. Restore the previous
release and runtime settings together, then verify discovery and the load balancer target.
For a later demo, disable its exception and listener routes first, keep the ordinary QA TLS
guard active, and revoke the disposable sessions. Remove demo resources only after confirming
they are isolated. To replace the recovered application instance, register and verify a
healthy replacement before draining the current instance.
