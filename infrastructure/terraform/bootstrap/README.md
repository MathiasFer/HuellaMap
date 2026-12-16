# Terraform Bootstrap

## Purpose

Configure a secure Amazon S3 backend for HuellaMap
Terraform remote state management.

## AWS Academy Restrictions

AWS Academy explicitly denies the
s3:GetBucketObjectLockConfiguration operation.

The initial S3 bucket is configured through an
automated PowerShell script using AWS CLI.

Subsequent supported infrastructure resources
are managed through Terraform.

## Security

- Bucket versioning.
- AES256 server-side encryption.
- Public access blocking.
- Native S3 state locking.
- Temporary AWS credentials.

## Remote State Structure

- bootstrap/terraform.tfstate
- shared/terraform.tfstate
- qa/terraform.tfstate
- prod/terraform.tfstate

## Initialization

1. Configure AWS Academy credentials.
2. Execute bootstrap.ps1.
3. Initialize the Terraform S3 backend.
4. Execute terraform validate.
5. Execute terraform plan.

## Validation

- Remote state successfully stored in Amazon S3.
- Terraform plan completed without changes.
- State locking enabled.

## Jira

HM-15: Configure Terraform bootstrap and remote state.