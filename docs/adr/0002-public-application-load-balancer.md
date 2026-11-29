# ADR 0002: Public Application Load Balancer

- Status: Accepted
- Date: 2026-11-28
- Ticket: HM-17
- Related: HM-16 (network and security foundation), ADR 0001 (single codebase strategy)

## Context

HM-16 delivered the VPC, the two public subnets, the internet gateway and the
three security groups. The platform still has no entry point: no URL that a
browser can reach, and no place where future instances can register as targets.

HM-17 must introduce that entry point without creating compute resources, ACM
certificates or Route 53 changes, and without duplicating code between QA and
Production.

AWS Academy imposes additional constraints:

- Cost must stay as low as possible; nothing in the free tier applies to an
  Application Load Balancer.
- Credentials are temporary and only usable for plan and apply.
- Resources must be removable by QA after the verification, otherwise the
  hourly cost keeps accumulating for the rest of the lab.

## Decision

1. **One reusable module, one instance.**
   `infrastructure/terraform/modules/load-balancer` owns the Application Load
   Balancer, its target groups, the listeners and the listener rules. The stack
   instantiates it once, so QA and Production share exactly the same code. The
   differences are expressed with the `lb_*` variables in `variables.tf`.

2. **Internet facing, in the two existing public subnets.**
   The module receives `public_subnet_ids` and the existing
   `alb_security_group_id` from HM-16. Nodes are created in two availability
   zones, which is also the minimum accepted by AWS. The load balancer security
   group only accepts 80 and 443 from `alb_ingress_cidr_blocks`
   (`0.0.0.0/0` by default); microservice ports stay reachable only from the
   load balancer security group.

3. **HTTP 200 fixed response until application targets exist.**
   The listener default action is `fixed-response` (`text/plain`, HTTP 200,
   body `HuellaMap <environment> - OK`). The route returns a verifiable answer
   on the first day, without EC2, an Auto Scaling Group or a health check that
   would inevitably fail. Switching later is a single variable:
   `lb_default_action = "forward"`.

4. **Target groups are configuration, not code.**
   `lb_target_groups` is a map keyed by service name with the port, protocol
   and health check attributes. The default entry is `app` on 8080 with a
   `/` health check accepting `200-399`. Additional services are added by
   editing the map, never by copying resources. Health check parameters are
   per target group so a service can expose its own probe path.

5. **Routing is prepared for a reverse proxy.**
   `lb_listener_rules` accepts host header and path pattern rules that are
   evaluated before the default action. It stays empty until a domain or
   multiple services exist, which keeps the first apply small and the plan
   readable.

6. **HTTPS is implemented but disabled.**
   There is no domain and therefore no ACM certificate yet. The module creates
   the HTTPS listener only when `lb_https_enabled` is true and
   `lb_certificate_arn` points to a certificate in the same region, with
   `ELBSecurityPolicy-TLS13-1-2-2021-06` as the default TLS policy. No
   certificate is requested in HM-17.

7. **No Elastic IPs and no Route 53 change.**
   The load balancer receives AWS managed public addresses, which are included
   in the load balancer price. The public DNS name is published as an output so
   that a future Route 53 alias record can consume `alb_zone_id` and
   `alb_dns_name`.

8. **Deletion protection is off by default.**
   QA must be able to destroy the load balancer after verification. Production
   is expected to set `lb_enable_deletion_protection = true` when the platform
   becomes permanent.

9. **Outputs cover every future consumer.**
   The stack exports `alb_dns_name`, `alb_arn`, `alb_zone_id`,
   `alb_http_listener_arn`, `alb_https_listener_arn`, `alb_target_group_arn(s)`
   and the ARN suffixes required by CloudWatch metric dimensions.

## Cost

Priced in `us-east-1` for a load balancer with two nodes and no measurable
traffic:

| Item | Unit price | Monthly reference |
| --- | --- | --- |
| Application Load Balancer hour | US$0.0225 per hour | about US$16.43 |
| Load Balancer Capacity Unit | US$0.008 per LCU hour, zero while idle | about US$0.00 |
| Public IPv4 address | US$0.005 per hour and address, one per availability zone | about US$7.30 for two zones |

The floor while the load balancer exists is therefore roughly **US$24 per
month**, before any LCU usage. Traffic, CloudWatch alarms and data transfer
are billed separately. This is the reason the QA verification includes a
`destroy` step when the load balancer is no longer needed.

## Consequences

- `http://<alb_dns_name>` must answer HTTP 200 with the configured body right
  after a successful apply, and the target groups are visible but empty.
- The load balancer is billed from the moment it exists; leaving it running
  after QA costs the amount documented above.
- Registering future compute only requires instances in the application
  security group registered in the target group and
  `lb_default_action = "forward"`.
- Listener rules are attached to the HTTP listener only. Mirroring them on the
  HTTPS listener is a follow up of the ticket that enables HTTPS.
- The health check path of each target group must return a 2xx or 3xx status
  before traffic is routed to a target; the defaults assume the application
  answers on `/`.
- No TLS termination, no certificate and no domain in this ticket, so the
  platform is reachable by IP based DNS name only.
