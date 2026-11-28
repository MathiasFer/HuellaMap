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

- `backend.hcl` â€” S3 backend parameters. Contains no credentials.
- `env.tfvars` â€” non sensitive infrastructure parameters for QA.
- `.terraform/` â€” Terraform initialization data, ignored by git.

## Commands

```powershell
cd infrastructure/terraform
./deploy.ps1 -Environment qa -Action init
./deploy.ps1 -Environment qa -Action plan
```

The account is validated before Terraform runs. If the AWS Academy credentials
belong to another account, every action fails before touching the state.
