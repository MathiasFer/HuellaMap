# QA Reports V3 validation only

Use `validate-qa-reports-v3.yml` on the reviewed `qa` ref with the existing QA credential source and `QA_REPORTS_VALIDATION_ROLE_ARN` set to an authorized read-only role in account 485209667102. The credential source must be allowed to assume that role. Keep the legacy Deploy QA workflow disabled during the reviewed workflow rollout if its push trigger would deploy a different candidate. Dispatch this separate workflow explicitly on `qa` after it is available there.

The run exercises all four Reports gates, checks the accepted immutable image and both serving paths before and after the tests, and publishes a Reports-only evidence artifact. It runs no image publishing, ECS deployment, or release-pointer updates. This artifact is outside the existing production promotion contract and cannot substitute for a full QA release manifest.

For Gateway readiness, wait for the owner-approved authentication evidence, authenticated Kafka ACL checks, and healthy dark projection tasks. Review a locked QA plan enabling only Search and Analytics exposure. Leave consumers paused while verifying public Search and the Analytics audience, role, and unauthenticated cases. Validate the consumers separately with synthetic Kafka events and keep Reports outbox publishing disabled.
