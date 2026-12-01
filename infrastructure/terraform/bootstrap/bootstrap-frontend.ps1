<#
.SYNOPSIS
    Creates and hardens the HuellaMap frontend artifact bucket for one AWS account.

.DESCRIPTION
    The frontend bucket is provisioned outside Terraform because the AWS
    Academy SCP denies s3:GetBucketObjectLockConfiguration, which the
    Terraform AWS provider calls whenever it reads an aws_s3_bucket resource.

    The script resolves the caller identity, creates the deterministic bucket
    huellamap-frontend-<environment>-<account_id> when it is missing and
    enforces versioning, the public access block and AES256 encryption in the
    same way as the HM-15 bootstrap does for the Terraform state bucket.

    The bucket policy (TLS-only traffic plus the optional deploy and read
    grants) stays in Terraform: aws_s3_bucket_policy never calls the Object
    Lock API, so apply remains compatible with the SCP.

    - With -Profile every AWS CLI call uses that named local profile.
    - ExpectedAccountId aborts before any write when the profile belongs to a
      different account, which keeps QA and PROD buckets isolated.

.EXAMPLE
    .\bootstrap-frontend.ps1 -Environment qa -Profile huellamap-qa -ExpectedAccountId 485209667102

.EXAMPLE
    .\bootstrap-frontend.ps1 -Environment prod -Profile huellamap-prod -ExpectedAccountId 911352156609
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("qa", "prod")]
    [string]$Environment,

    [string]$Region = "us-east-1",
    [string]$Project = "huellamap",
    [string]$Profile = "",
    [string]$ExpectedAccountId = ""
)

$ErrorActionPreference = "Stop"

function Assert-AwsSuccess {
    if (${global:LASTEXITCODE} -ne 0) {
        throw "AWS CLI operation failed with exit code ${global:LASTEXITCODE}."
    }
}

$AwsArgs = @()
if ($Profile) {
    $AwsArgs = @("--profile", $Profile)
}

$AccountId = aws @AwsArgs sts get-caller-identity `
    --query Account `
    --output text

Assert-AwsSuccess

$AccountId = ("$AccountId").Trim()

if ($ExpectedAccountId -and $AccountId -ne $ExpectedAccountId) {
    throw "AWS account mismatch: the active credentials belong to account $AccountId but $ExpectedAccountId was expected. Verify the profile before creating or changing any bucket."
}

$Bucket = "$Project-frontend-$Environment-$AccountId"

Write-Host "AWS account: $AccountId"
if ($Profile) {
    Write-Host "AWS profile: $Profile"
}
Write-Host "Frontend bucket: $Bucket"

$ExistingBuckets = aws @AwsArgs s3api list-buckets `
    --query "Buckets[].Name" `
    --output json

Assert-AwsSuccess

if ($Bucket -notin ($ExistingBuckets | ConvertFrom-Json)) {

    if ($Region -eq "us-east-1") {
        aws @AwsArgs s3api create-bucket `
            --bucket $Bucket `
            --region $Region
    }
    else {
        aws @AwsArgs s3api create-bucket `
            --bucket $Bucket `
            --region $Region `
            --create-bucket-configuration "LocationConstraint=$Region"
    }

    Assert-AwsSuccess

    Write-Host "Bucket created."
}
else {
    Write-Host "Bucket already exists."
}

aws @AwsArgs s3api put-bucket-versioning `
    --bucket $Bucket `
    --versioning-configuration Status=Enabled

Assert-AwsSuccess

aws @AwsArgs s3api put-public-access-block `
    --bucket $Bucket `
    --public-access-block-configuration `
    "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"

Assert-AwsSuccess

$Encryption = aws @AwsArgs s3api get-bucket-encryption `
    --bucket $Bucket `
    --query "ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault.SSEAlgorithm" `
    --output text

Assert-AwsSuccess

if ($Encryption -ne "AES256") {
    throw "Unexpected encryption configuration."
}

Write-Host "Encryption: $Encryption"

Write-Host "Bootstrap completed successfully."
Write-Host "Next steps: run 'terraform state rm module.frontend_s3.aws_s3_bucket.this' for the stack, then deploy.ps1 -Environment $Environment -Action apply."
