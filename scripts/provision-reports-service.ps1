<#
.SYNOPSIS
    Prepares private Reports Service object storage and non-overwriting SSM secret bundles.

.EXAMPLE
    .\scripts\provision-reports-service.ps1 -Environment qa -AwsProfile huellamap-qa `
        -DataHost 10.10.10.10 `
        -IssuerUri https://matiasfernandezqa1.distribuidauce.org/auth/realms/huellamap `
        -N8nWebhookUrl https://n8n.internal.example/webhook/huellamap-report
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("qa", "prod")]
    [string]$Environment,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[A-Za-z0-9.-]+$")]
    [string]$DataHost,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^https://\S+/auth/realms/huellamap$")]
    [string]$IssuerUri,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^https://\S+/webhook/huellamap-report$")]
    [string]$N8nWebhookUrl,

    [Parameter(Mandatory = $false)]
    [string]$AwsProfile
)

$ErrorActionPreference = "Stop"
$region = "us-east-1"
$expectedAccount = if ($Environment -eq "qa") { "485209667102" } else { "911352156609" }
$profileArgs = @()
if ($AwsProfile) { $profileArgs = @("--profile", $AwsProfile) }

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
    throw "AWS CLI was not found in PATH."
}

$actualAccount = & aws sts get-caller-identity @profileArgs --query Account --output text --region $region 2>$null
if ($LASTEXITCODE -ne 0 -or $actualAccount.Trim() -ne $expectedAccount) {
    throw "AWS account guard failed for $Environment; expected account $expectedAccount."
}

$prefix = "/huellamap/$Environment"
$reportsParameter = "$prefix/app/secrets/reports-service"
$n8nParameter = "$prefix/app/secrets/n8n"
$reportsPasswordParameter = "$prefix/data/postgres/reports-password"
$bucket = "huellamap-reports-$Environment-$expectedAccount"
$temporaryFiles = [System.Collections.Generic.List[string]]::new()

function New-RandomSecret {
    param([int]$Bytes = 32)
    $buffer = New-Object byte[] $Bytes
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($buffer) } finally { $generator.Dispose() }
    return [Convert]::ToBase64String($buffer).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

function Convert-SecureStringToPlainText {
    param([Security.SecureString]$Value)
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Value)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
}

function Write-Utf8JsonFile {
    param([object]$Value)
    $path = Join-Path $env:TEMP ("huellamap-reports-" + [Guid]::NewGuid().ToString("N") + ".json")
    $json = ConvertTo-Json -InputObject $Value -Depth 10 -Compress
    [System.IO.File]::WriteAllText($path, $json, (New-Object System.Text.UTF8Encoding($false)))
    $temporaryFiles.Add($path)
    return $path
}

function Assert-ParameterDoesNotExist {
    param([string]$Name)
    $checkArgs = @("ssm", "get-parameter", "--name", $Name, "--query", "Parameter.Name", "--output", "text")
    $result = & aws @checkArgs @profileArgs --region $region 2>&1
    if ($LASTEXITCODE -eq 0) {
        throw "Refusing to overwrite existing SSM parameter $Name."
    }
    if (($result -join "`n") -notmatch "ParameterNotFound") {
        throw "Could not safely check whether SSM parameter $Name exists."
    }
}

function Set-SecureParameter {
    param([string]$Name, [string]$Description, [string]$Value)
    $parameter = @{
        Name        = $Name
        Description = $Description
        Type        = "SecureString"
        Value       = $Value
        Overwrite   = $false
        Tags        = @(
            @{ Key = "Project"; Value = "huellamap" },
            @{ Key = "Environment"; Value = $Environment },
            @{ Key = "Tier"; Value = "app" },
            @{ Key = "Ticket"; Value = "HM-24" }
        )
    }
    $file = Write-Utf8JsonFile $parameter
    & aws ssm put-parameter --cli-input-json "file://$file" @profileArgs --region $region --no-cli-pager | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Failed to create SSM parameter $Name." }
    Write-Host "Created SecureString parameter $Name."
}

try {
    Assert-ParameterDoesNotExist $reportsParameter
    Assert-ParameterDoesNotExist $n8nParameter

    $databaseArgs = @("ssm", "get-parameter", "--name", $reportsPasswordParameter,
        "--with-decryption", "--query", "Parameter.Value", "--output", "text")
    $reportsPassword = & aws @databaseArgs @profileArgs --region $region 2>$null
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($reportsPassword)) {
        throw "The existing Reports database password could not be read; it was not changed."
    }

    if ([string]::IsNullOrWhiteSpace($env:GROQ_API_KEY)) {
        $groqKey = Convert-SecureStringToPlainText (Read-Host "Groq API key (leave empty to keep AI analysis disabled)" -AsSecureString)
    } else {
        $groqKey = $env:GROQ_API_KEY
    }
    $webhookSecret = New-RandomSecret
    $n8nEncryptionKey = New-RandomSecret

    $headArgs = @("s3api", "head-bucket", "--bucket", $bucket)
    & aws @headArgs @profileArgs --region $region --no-cli-pager 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        & aws s3api create-bucket --bucket $bucket @profileArgs --region $region --no-cli-pager | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Could not create the environment's Reports image bucket." }
    }

    & aws s3api put-public-access-block --bucket $bucket @profileArgs --region $region --no-cli-pager `
        --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not block public access to the Reports image bucket." }

    & aws s3api put-bucket-ownership-controls --bucket $bucket @profileArgs --region $region --no-cli-pager `
        --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not enforce bucket ownership controls." }

    & aws s3api put-bucket-encryption --bucket $bucket @profileArgs --region $region --no-cli-pager `
        --server-side-encryption-configuration 'Rules=[{ApplyServerSideEncryptionByDefault={SSEAlgorithm=AES256}}]' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not enable default encryption for the image bucket." }

    $bucketPolicy = @{
        Version = "2012-10-17"
        Statement = @(@{
            Sid       = "DenyInsecureTransport"
            Effect    = "Deny"
            Principal = "*"
            Action    = "s3:*"
            Resource  = @("arn:aws:s3:::$bucket", "arn:aws:s3:::$bucket/*")
            Condition = @{ Bool = @{ "aws:SecureTransport" = "false" } }
        })
    }
    $policyFile = Write-Utf8JsonFile $bucketPolicy
    & aws s3api put-bucket-policy --bucket $bucket --policy "file://$policyFile" @profileArgs --region $region --no-cli-pager | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not enforce TLS for the image bucket." }

    $issuerJwksUri = "http://identity-service:8080/auth/realms/huellamap/protocol/openid-connect/certs"
    $groqEnabled = if ([string]::IsNullOrWhiteSpace($groqKey)) { "false" } else { "true" }
    $reportsBundle = @(
        "REPORTS_DB_URL=jdbc:postgresql://${DataHost}:5432/reports"
        "REPORTS_DB_USER=reports"
        "REPORTS_DB_PASSWORD=$reportsPassword"
        "KAFKA_BOOTSTRAP_SERVERS=${DataHost}:9092"
        "REPORTS_KAFKA_TOPIC=reports.events"
        "REPORTS_KAFKA_RETENTION_MS=604800000"
        "REPORTS_KAFKA_RETENTION_BYTES=1073741824"
        "REPORTS_S3_BUCKET=$bucket"
        "AWS_REGION=$region"
        "OIDC_ISSUER_URI=$IssuerUri"
        "OIDC_JWKS_URI=$issuerJwksUri"
        "OIDC_AUDIENCE=reports-service"
        "N8N_WEBHOOK_URL=$N8nWebhookUrl"
        "N8N_WEBHOOK_SECRET=$webhookSecret"
        "GROQ_ENABLED=$groqEnabled"
        "GROQ_API_KEY=$groqKey"
        "GROQ_MODEL=qwen/qwen3.8-27b"
        "GROQ_MAX_REQUESTS_PER_HOUR=10"
    ) -join "`n"
    $n8nBundle = @(
        "N8N_ENCRYPTION_KEY=$n8nEncryptionKey"
        "N8N_WEBHOOK_SECRET=$webhookSecret"
    ) -join "`n"

    Set-SecureParameter $reportsParameter "Reports Service runtime configuration" $reportsBundle
    Set-SecureParameter $n8nParameter "n8n encryption and authenticated webhook configuration" $n8nBundle
    Write-Host "Private S3 bucket prepared: $bucket."
    Write-Host "Existing database credentials were reused without modification."
    Write-Host "Grant the Reports EC2 role bucket-scoped s3:GetObject, s3:PutObject, and s3:DeleteObject permissions before deployment."
    Write-Host "Bind the n8n Header Auth credential to the value in the n8n SecureString parameter; do not print it."
}
finally {
    foreach ($file in $temporaryFiles) {
        if (Test-Path -LiteralPath $file) {
            Remove-Item -LiteralPath $file -Force
        }
    }
    $reportsPassword = $null
    $groqKey = $null
    $webhookSecret = $null
    $n8nEncryptionKey = $null
}
