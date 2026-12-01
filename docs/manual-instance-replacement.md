# Manual application instance replacement

Automatic rolling instance refresh is disabled (`instance_refresh_enabled =
false`): the AWS Academy SCP denies `autoscaling:StartInstanceRefresh`, so a
Terraform apply that changes the launch template version can never roll the
application instances itself. Use this guarded procedure instead.

The procedure scales the group up before terminating anything, so `min_size`
instances keep serving throughout and `desired_capacity` returns to its
original value at the end.

## Preconditions

- The launch template default version is the version to deploy.
- The target group reports the current instance healthy.
- The caller may call `autoscaling:SetDesiredCapacity` and
  `autoscaling:TerminateInstanceInAutoScalingGroup` (profile `huellamap-qa`
  in QA; the SCP only denies `autoscaling:StartInstanceRefresh`).

## Procedure (QA example)

1. Record the current instance and capacity (expect `min=1`, `desired=1`,
   `max=2`):

   ```bash
   aws autoscaling describe-auto-scaling-groups \
     --auto-scaling-group-names huellamap-qa-asg \
     --query 'AutoScalingGroups[0].[MinSize,DesiredCapacity,MaxSize,Instances[0].InstanceId]' \
     --output text
   ```

2. Scale up by one. The new instance launches with the current launch
   template version while the old instance keeps serving:

   ```bash
   aws autoscaling set-desired-capacity \
     --auto-scaling-group-name huellamap-qa-asg \
     --desired-capacity 2
   ```

   Guard: never set `desired_capacity` above `max_size`.

3. Wait until a second instance reports `InService` and `Healthy` on the new
   launch template version:

   ```bash
   aws autoscaling describe-auto-scaling-groups \
     --auto-scaling-group-names huellamap-qa-asg \
     --query 'AutoScalingGroups[0].Instances[].[InstanceId,LifecycleState,HealthStatus,LaunchTemplate.Version]' \
     --output text
   ```

4. Terminate the instance recorded in step 1 and let the group decrement
   `desired_capacity` back to its original value:

   ```bash
   aws autoscaling terminate-instance-in-auto-scaling-group \
     --instance-id <OLD_INSTANCE_ID> \
     --should-decrement-desired-capacity
   ```

   Guard: only terminate the instance identified in step 1 as `InService`;
   never terminate the last healthy instance while `desired_capacity` is 1.

5. Verify the end state: `desired_capacity` is back to 1, exactly one
   `InService` instance runs the new launch template version, and the target
   group is healthy.

The CPU target-tracking policy may scale the group back in between steps 2
and 4. Whatever the group terminates on its own, step 5 must show a healthy
instance on the new launch template version; repeat the procedure if it does
not.

## Rollback

If the new instance fails to become healthy before step 4, terminate the NEW
instance with `--should-decrement-desired-capacity` instead; the old instance
keeps serving and capacity returns to the original value.

For other environments replace the group name (for example
`huellamap-prod-asg`) and keep the same scale-up, wait, terminate-old order.
