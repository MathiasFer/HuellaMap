<#
.SYNOPSIS
    Creates and hardens the HuellaMap Terraform state bucket for one AWS account.

.DESCRIPTION
    Resolves the caller identity, creates the state bucket when it is missing
    and enforces versioning, public access blocking and AES256 encryption.
    The backend file is written only after every validation succeeded.

    - Without -Profile the default AWS credential chain is used, exactly as in
      previous versions of this script.
    - With -Profile every AWS CLI call uses that named local profile.
    - ExpectedAccountId aborts before any write when the profile belongs to a
      different account, which keeps QA and PROD state buckets isolated.
    - BackendFile selects the generated backend file, so the PROD bootstrap
      can write backend.prod.local.hcl without touching the QA file.

.EXAMPLE
    .\bootstrap.ps1

.EXAMPLE
    .\bootstrap.ps1 -Profile huellamap-prod -ExpectedAccountId 911352156609 -BackendFile backend.prod.local.hcl
#>
param(
    [string]$Region = "us-east-1",
    [string]$Project = "huellamap",
    [string]$Profile = "",
    [string]$ExpectedAccountId = "",
    [string]$BackendFile = "backend.local.hcl"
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

$Bucket = "$Project-tfstate-$AccountId-$Region"

Write-Host "AWS account: $AccountId"
if ($Profile) {
    Write-Host "AWS profile: $Profile"
}
Write-Host "State bucket: $Bucket"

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

$BackendPath = $BackendFile
if (-not [System.IO.Path]::IsPathRooted($BackendPath)) {
    $BackendPath = Join-Path $PSScriptRoot $BackendPath
}

@"
bucket = "$Bucket"
region = "$Region"
"@ | Set-Content `
    $BackendPath `
    -Encoding ASCII

Write-Host "Bootstrap completed successfully."
Write-Host "Backend configuration generated: $BackendPath"
