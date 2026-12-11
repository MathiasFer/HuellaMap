# HM-36 QA compute decision and synthetic ECS auto scaling

Keep Identity and Reports traffic on the existing EC2 application ASG for
academic delivery. ECS Fargate independently scales the isolated synthetic
service and remains an optional demonstration. Scale it to zero when idle.
Retain the existing ALB, persistent EC2 instance, volumes, buckets and TLS
configuration. If the academic delivery later requires an independently
deployable Reports runtime, separate EC2 application groups and immutable
images can provide deployment isolation. A shared Academy instance profile
still grants shared AWS permissions.

The QA account exposes LabRole as the only role that trusts ECS tasks.
The learner principal's IAM simulation reports implicit denial for creating
roles and attaching policies. The ECS Application Auto Scaling service-linked
role controls ECS capacity and CloudWatch alarms. It does not grant workload
permissions. Migrate real Reports to Fargate only when authorized, distinct
execution and task roles with least privilege and PassRole are available.

## Exercise the pilot

The normal QA env.tfvars keeps the pilot represented in Terraform with zero
tasks, no CPU load and no scaling policy. Other environments default to no
pilot. Run only against QA account 485209667102 in us-east-1. Use the QA
backend and profile setup documented in reports-ecs-pilot.md.

From the repository root, after account verification and backend init:

```powershell
$qa = (Resolve-Path infrastructure/terraform/environments/qa).Path
$env:TF_DATA_DIR = Join-Path $qa '.terraform'
$stack = '-chdir=infrastructure/terraform/stacks/platform'
terraform $stack plan -input=false "-var-file=$qa/env.tfvars" "-var-file=$qa/reports-ecs-autoscaling.tfvars.example" '-target=module.reports_ecs' "-out=$qa/hm36-autoscaling.tfplan"
terraform $stack show "$qa/hm36-autoscaling.tfplan"
```

Review the saved plan before applying. The exercise may replace the pilot task
definition revision, update its ECS service and create its two scaling
resources. The exercise uses ECSServiceAverageCPUUtilization at 60 percent,
between one and two tasks, with configurable scale-out and scale-in cooldowns
(defaults 60 and 180 seconds). The exercise overlay runs a local CPU-only
workload for nine minutes in each task after a three-minute startup delay. The delay limits how much of the load window overlaps the previous target draining. The workload sends no traffic to QA services.
The ordinary health endpoint remains active. Observe one-minute AWS/ECS
CPUUtilization, Application Auto Scaling activities, ECS task count and ALB
target health. A new task caused by rolling replacement is separate from a
scaling activity. AWS suspends target-tracking scale-in during ECS deployments.

Avoid overlapping Terraform deploys while this overlay is active. It declares
one task as the initial capacity and Application Auto Scaling then controls
the live desired count for the exercise. Applying the exercise overlay
again while two tasks are running can reset capacity. Persistent auto scaling
would require a Terraform ownership design for desired count before CI/CD
adoption.

## Return the pilot to idle

Plan with `-destroy` using base QA env.tfvars and target the scalable target and policy
addresses first. Inspect the plan for sole deletion of those two resources.
After applying that saved plan, generate a second targeted plan for the
Reports ECS module with base QA env.tfvars only. Review that it updates the
synthetic service to desired count zero and replaces only the load-enabled task
definition revision. Confirm that the ECS running, pending and desired counts
are zero, the target group is empty, and a fresh targeted plan reports no
changes. Retain the shared AWS service-linked role and the pilot infrastructure.
The synthetic target group has a 300-second deregistration delay.

## QA execution evidence

On 2026-12-08 (UTC-05:00), Application Auto Scaling registered the target
and created the AWS service-linked role. The 60 percent alarm required
three consecutive one-minute datapoints. The initial trial averaged
approximately 49 percent during rollout. The next trial peaked near
100 percent for only two samples. Delaying the bounded load allowed five
consecutive samples between 99.92 and 100 percent from 00:41 to 00:45.

| Policy activity | Start | End | Duration |
| --- | --- | --- | --- |
| Scale out from one to two | 00:46:26.480 | 00:47:28.651 | 62.171 s |
| Scale in from two to one | 01:16:21.640 | 01:16:52.712 | 31.072 s |

Both activities reported Successful and referenced the corresponding
CloudWatch alarm. The ALB reported both tasks healthy at 00:47:24.
From 01:00 through 01:15, one-minute average CPU was approximately 0.06
percent. The Academy session was revoked during observation. A renewed
session recovered the historical scale-in activity and verified the
remaining healthy target before parking.

The final apply removed the scalable target and policy, parked the ECS
service at zero tasks, and restored its health-only task definition. AWS
reported zero desired, running and pending tasks, zero pilot targets and
zero policy alarms. The scoped plan reported no changes. The full QA plan
still reported only the pre-existing compute ASG and Launch Template
updates and was kept as a plan.

The existing ALB listeners and rules were identical to the pre-test
snapshot. The application ASG retained desired capacity one and Launch
Template version four, but later EC2 health and launch events left the
application target group empty. The initial EC2 replacement occurred
after both automatic ECS scaling activities. Subsequent launches reported
Client.InternalError. The scoped Terraform applies had no ASG or launch
template changes.
