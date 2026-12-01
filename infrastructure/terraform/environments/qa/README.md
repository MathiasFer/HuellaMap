# QA Environment

AWS account: `485209667102` (AWS Academy)  
Region: `us-east-1`  
State key: `qa/terraform.tfstate`  
VPC: `10.10.0.0/16`

| Subnet | CIDR | Tier |
| --- | --- | --- |
| public-1 | 10.10.0.0/20 | public |
| public-2 | 10.10.16.0/20 | public |
| private-1 | 10.10.32.0/20 | private |
| private-2 | 10.10.48.0/20 | private |

## Files

- `backend.hcl` - S3 backend parameters. Contains no credentials.
- `env.tfvars` - non sensitive infrastructure parameters for QA.
- `.terraform/` - Terraform initialization data, ignored by git.

## State

QA state lives only in Amazon S3:
`s3://huellamap-tfstate-485209667102-us-east-1/qa/terraform.tfstate`.
The repository contains no state file. `.terraform/` and `qa.tfplan` are local,
ignored artifacts that can be deleted and recreated without data loss.

## Commands

```powershell
cd infrastructure/terraform
./deploy.ps1 -Environment qa -Action init -AwsProfile huellamap-qa
./deploy.ps1 -Environment qa -Action plan -AwsProfile huellamap-qa
```

The account is validated before Terraform runs. If the AWS Academy credentials
belong to another account, every action fails before touching the state.


## Public HTTPS cutover

The canonical URL is https://qa.huellamap.dynv6.net. The dynv6 DNS records
point to the existing ALB and validate the ACM certificate. Keep the validation
record in place for renewal.

1. Apply the reviewed QA plan from the platform stack. Existing application
   instances do not rerun user data. Verify their Nginx configuration matches
   the repository before opening authentication and Reports through HTTPS.
2. Connect to the running Keycloak through the existing private SSM tunnel.
   Use the client configuration script to update the persistent public web
   client in place. Keycloak startup skips importing an existing realm, so
   the image's updated realm JSON alone will not migrate the live client.
3. Run the QA hostname migration below. It updates only the Keycloak
   hostname and Reports JWT issuer in the existing SecureStrings. Run it
   outside any concurrent secret provisioning or QA deployments.
4. Confirm two distinct enabled QA user accounts can log in with the default
   USER role. Set their credentials as the four QA E2E environment secrets
   before merging dev into qa. The push to qa triggers Deploy QA.

From the repository root, after the plan review:

```powershell
foreach ($key in 'AWS_ACCESS_KEY_ID','AWS_SECRET_ACCESS_KEY','AWS_SESSION_TOKEN','AWS_SECURITY_TOKEN') {
    [Environment]::SetEnvironmentVariable($key, $null, 'Process')
}
$env:AWS_PROFILE = 'huellamap-qa'
$env:AWS_DEFAULT_PROFILE = 'huellamap-qa'
$env:AWS_REGION = 'us-east-1'
$env:TF_DATA_DIR = (Resolve-Path .\infrastructure\terraform\environments\qa\.terraform).Path
if ((aws sts get-caller-identity --profile huellamap-qa --query Account --output text) -ne '485209667102') {
    throw 'Wrong AWS account'
}
terraform -chdir=infrastructure/terraform/stacks/platform apply -input=false ../../environments/qa/qa.tfplan
```

With the Keycloak SSM port forward listening at localhost:8180, run from a
second terminal. The first command prompts for the existing administrator.
The second does not create or rotate any credentials.

```powershell
.\scripts\configure-keycloak-web-client.ps1 -BaseUrl 'http://localhost:8180/auth'
.\scripts\provision-identity-secrets.ps1 -AwsProfile huellamap-qa -MigrateQaHostname
```

After Deploy QA succeeds, verify the public health endpoint and OIDC issuer
with normal certificate verification, test registration and logout in a
browser, and submit a disposable report with an image to check retrieval and
Groq inference. The QA E2E gate exercises upload and retrieval over the ALB
with two isolated accounts.
