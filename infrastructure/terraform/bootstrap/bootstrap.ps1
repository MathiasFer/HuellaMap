param(
    [string]$Region = "us-east-1",
    [string]$Project = "huellamap"
)

$ErrorActionPreference = "Stop"

function Assert-AwsSuccess {
    if ($LASTEXITCODE -ne 0) {
        throw "AWS CLI operation failed."
    }
}

$AccountId = aws sts get-caller-identity `
    --query Account `
    --output text

Assert-AwsSuccess

$Bucket = "$Project-tfstate-$AccountId-$Region"

Write-Host "State bucket: $Bucket"

$ExistingBuckets = aws s3api list-buckets `
    --query "Buckets[].Name" `
    --output json

Assert-AwsSuccess

if ($Bucket -notin ($ExistingBuckets | ConvertFrom-Json)) {

    if ($Region -eq "us-east-1") {
        aws s3api create-bucket `
            --bucket $Bucket `
            --region $Region
    }
    else {
        aws s3api create-bucket `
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

aws s3api put-bucket-versioning `
    --bucket $Bucket `
    --versioning-configuration Status=Enabled

Assert-AwsSuccess

aws s3api put-public-access-block `
    --bucket $Bucket `
    --public-access-block-configuration `
    "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"

Assert-AwsSuccess

$Encryption = aws s3api get-bucket-encryption `
    --bucket $Bucket `
    --query "ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault.SSEAlgorithm" `
    --output text

Assert-AwsSuccess

if ($Encryption -ne "AES256") {
    throw "Unexpected encryption configuration."
}

Write-Host "Encryption: $Encryption"

@"
bucket = "$Bucket"
region = "$Region"
"@ | Set-Content `
    (Join-Path $PSScriptRoot "backend.local.hcl") `
    -Encoding ASCII

Write-Host "Bootstrap completed successfully."
Write-Host "Backend configuration generated."