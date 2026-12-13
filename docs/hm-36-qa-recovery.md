# HM-36 QA application recovery and replacement limits

On 2026-12-08 at 02:20:56 UTC-05:00, CloudTrail recorded a successful
StopInstances for the prior application instance under the Vocareum role.
EC2 Auto Scaling then removed it based on EC2 health, even though the ASG
also uses ELB health and has a 300-second grace period. The application
target group probes / on port 8080 every 30 seconds.

For an observed automatic replacement, CloudTrail recorded successful
RunInstances and CreateGrant, followed by AccessDenied on kms:Decrypt for
the instance's aws:ec2-infrastructure role, then EC2 Client.InternalError.
The denied key is the enabled AWS-managed alias/aws/ebs key. The registered
replacement launched manually with the same encrypted root configuration
and AWS-managed key. Escalate recurring automatic launch failures to the
Academy administrator or AWS with instance ID and UTC CloudTrail timestamps.
The current evidence identifies the denied operation on one replacement.
The internal reason the managed key did not authorize that principal remains
unverified. Academy also denies StartInstanceRefresh. Preserve encryption.

## Recovery procedure

1. Verify account 485209667102 and profile huellamap-qa in us-east-1. Check
   that the existing ASG has desired capacity one and an empty target group.
2. Launch one instance from the current, verified QA launch template revision.
   Select a public subnet through the template's device-index-0 network
   interface override, with the existing app security group and public egress.
   Use an idempotency token and record the instance ID. Do not supply a
   top-level subnet override when the launch template defines an interface.
3. After the instance is running, attach it to huellamap-qa-asg. Wait until the
   attached instance is InService before enabling temporary scale-in
   protection, then return desired capacity to one.
4. Verify the ALB target, the real frontend asset, Keycloak discovery/JWKS,
   Reports and private data connectivity. Nginx can serve the bootstrap page
   while ECR images are downloading. A healthy ALB target does not prove that
   Keycloak and Reports finished booting.
5. Remove temporary scale-in protection once the app is stable. Recheck that
   the ECS synthetic pilot has zero tasks. Do not manually stop an ASG member
   during ordinary maintenance. Use the existing maintenance procedure.

## Terraform boundary

QA pins the verified AL2023 AMI ami-000d209a4fc9822c4 to avoid implicit
roll-forward from the public SSM AMI alias. Review and boot-test a replacement
before changing the pin. The inspected, targeted plan updated the Launch Template in place to embed
the existing HTTPS geocoding proxy and advanced the ASG reference to version
5. The apply reported zero additions, two updates and zero deletions.
Instance refresh stayed disabled and the recovered instance
i-0038b091765fe3947 remained healthy in the existing target group at desired
capacity one. Its runtime Nginx configuration was validated and reloaded
with the same embedded content. Temporary scale-in protection was removed.
The ALB, persistent data and parked ECS pilot were retained.

The compiled frontend asset, health endpoint, Keycloak discovery and JWKS,
and public Reports JSON returned HTTP 200. Anonymous Reports /mine
returned 401 and HTTP origin authentication requests returned 403.
The existing data verifier checked PostgreSQL role authentication and
PostGIS, a temporary Kafka produce/consume round trip, authenticated
Elasticsearch, the existing EBS mount and private data connectivity from
the recovered app host.

The HTTPS geocoding proxy now reaches the Reports upstream and HTTP
geocoding receives 403. The currently deployed Reports JAR lacks
GeocodingController and returns 401 on the HTTPS route. A reviewed release
containing the controller is required for functional geocoding validation.

The post-apply full QA plan contained no managed resource actions. It only
reported an output refresh for the existing data instance public IP after
observing external address drift. The private services and persistent
volume were unchanged by the recovery. The output-only plan was left
unapplied. The application HTTPS checks still returned 200 after the launch
template reference advanced to version 5.

## Recovery after the December 10 Academy restart

Five consecutive failed ASG launches matched CloudTrail kms:Decrypt
AccessDenied events for each aws:ec2-infrastructure instance session.
The latest correlation was i-0f7ad75c53d16eaa5 at 2026-12-11 00:25:51 UTC.
The manual launch used the current lt-082d403d53bba2b95 revision 6 in
subnet-0842b2d699e6e8454, with the existing app security group and encrypted
root. i-0c2805bf5d7bbcb49 attached successfully. Both target groups were
healthy at desired capacity one, then temporary scale-in protection was removed.

Bootstrap picked up both durable RDS activation markers. The exact pinned
Identity and Reports digests were unchanged. Both running containers had
verified RDS TLS configuration with the CA mounted. The original database
reported keycloak and reports NOLOGIN and zero sessions for those users.
Kafka, Elasticsearch and PostgreSQL health checks passed and n8n health
returned 200. Public health, frontend asset, Keycloak discovery/JWKS and
Reports listing returned 200. API Gateway returned 200 for the public
listing and 401 without credentials on the protected listing. No ECS
migration or encryption change was made.
