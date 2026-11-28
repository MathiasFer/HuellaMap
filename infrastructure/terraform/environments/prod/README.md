# Production Environment

Production is provisioned as templates only. No production resource is deployed
by HM-16 and no production state exists yet.

VPC: `10.20.0.0/16`  
State key: `prod/terraform.tfstate`

| Subnet | CIDR | Tier |
| --- | --- | --- |
| public-1 | 10.20.0.0/20 | public |
| public-2 | 10.20.16.0/20 | public |
| private-1 | 10.20.32.0/20 | private |
| private-2 | 10.20.48.0/20 | private |

## Activation

1. Run `bootstrap/bootstrap.ps1` inside the production AWS account. This
   creates the production state bucket through the AWS CLI, as required by the
   AWS Academy restrictions documented in HM-15.
2. Copy `backend.hcl.example` to `backend.hcl` and replace
   `REPLACE_WITH_PROD_ACCOUNT_ID` in `bucket` and `allowed_account_ids`.
3. Copy `env.tfvars.example` to `env.tfvars` and replace
   `REPLACE_WITH_PROD_ACCOUNT_ID` in `expected_account_id`.
4. Validate and plan:

```powershell
cd infrastructure/terraform
./deploy.ps1 -Environment prod -Action validate
./deploy.ps1 -Environment prod -Action plan
```

Until both files are completed, every production action fails fast with an
explanatory message. `allowed_account_ids` and `expected_account_id` prevent a
plan against the wrong account.
