# ADR 0012: Private database access through Session Manager

## Decision

People reach the QA PostgreSQL through an optional host in a private subnet, with a Session Manager tunnel to one fixed host and port. There is no SSH, public address or inbound rule. It is off by default.

## Context

RDS is private and must stay private. An SSH bastion needs an open port and keys to protect. AWS Academy does not allow new roles, and its `LabInstanceProfile` gives too many permissions.

## Consequences

- AWS records who opened each session. The traffic of the database is not recorded.
- The two private endpoints cost money while they exist, so they are part of the disposable stack.
- Terraform refuses `LabInstanceProfile`. **Without another profile it cannot be activated**, and its criteria stay open in HM-56 (#194).
- Until then, the maintenance tasks run inside ECS, without a tunnel.

Procedure: [private QA database access](../hm-56-private-database-access.md).
