<#
.SYNOPSIS
    Provisions the one-time n8n secrets into AWS Systems Manager Parameter Store.

.DESCRIPTION
    Creates the environment-specific automation secrets consumed by the private
    n8n deployment (scripts/deploy-n8n.sh -> scripts/n8n-remote.sh):

      /huellamap/<env>/automation/N8N_ENCRYPTION_KEY
      /huellamap/<env>/automation/N8N_WEBHOOK_SECRET

    This is the only unavoidable manual bootstrap step. It is non-interactive
    and idempotent: existing parameters are never overwritten, so re-running it
    preserves the existing n8n credential encryption key and webhook secret.
    Pass -AutoGenerate to create any missing value with a cryptographically
    random Base64 string. Values are never printed.

.PARAMETER Environment
    Target environment: qa or prod.

.PARAMETER AwsProfile
    AWS CLI profile to use (for example huellamap-qa or huellamap-prod).

.PARAMETER AutoGenerate
    Generate missing secrets automatically. Required to create a new parameter;
    without it, a missing parameter fails the script instead of prompting.

.EXAMPLE
    .\scripts\provision-n8n-secrets.ps1 -Environment qa -AwsProfile huellamap-qa -AutoGenerate
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("qa", "prod")]
    [string]$Environment,

    [Parameter(Mandatory = $false)]
    [string]$AwsProfile,

    [Parameter(Mandatory = $false)]
    [switch]$AutoGenerate
)

$ErrorActionPreference = "Stop"

function New-SecureRandomBase64 {
    param([int]$Bytes = 32)
    $buffer = New-Object byte[] $Bytes
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($buffer)
    } finally {
        $rng.Dispose()
    }
    return [Convert]::ToBase64String($buffer)
}

$prefix = "/huellamap/$Environment/automation"
$expectedAccount = if ($Environment -eq "qa") { "485209667102" } else { "911352156609" }

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) { throw "AWS CLI was not found in PATH." }
$awsArgs = @("--region", "us-east-1")
if ($AwsProfile) {
    $awsArgs += @("--profile", $AwsProfile)
}
$actualAccount = (& aws sts get-caller-identity @awsArgs --query Account --output text).Trim()
if ($LASTEXITCODE -ne 0 -or $actualAccount -ne $expectedAccount) {
    throw "AWS account guard failed: expected $expectedAccount for $Environment, got '$actualAccount'."
}

$secretsToProvision = @(
    @{ Key = "N8N_ENCRYPTION_KEY"; Description = "n8n credential encryption key; back up with the n8n data volume and never rotate casually" },
    @{ Key = "N8N_WEBHOOK_SECRET"; Description = "Shared Header Auth secret between Reports Service and the n8n webhook" }
)

Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "HuellaMap n8n Secret Provisioning" -ForegroundColor Cyan
Write-Host "Environment: $Environment | SSM Prefix: $prefix" -ForegroundColor Cyan
Write-Host "======================================================================" -ForegroundColor Cyan

foreach ($item in $secretsToProvision) {
    $paramName = "$prefix/$($item.Key)"
    Write-Host "`nProcessing: $paramName ($($item.Description))..." -ForegroundColor Yellow

    $metadata = & aws ssm describe-parameters @awsArgs --parameter-filters "Key=Name,Option=Equals,Values=$paramName" --query 'Parameters[0].Type' --output text
    if ($LASTEXITCODE -ne 0) { throw "Unable to inspect parameter metadata: $paramName" }
    if ($metadata -eq 'SecureString') {
        Write-Host "  Parameter exists. Preserving the current value without overwrite." -ForegroundColor DarkGray
        continue
    }
    if ($metadata -ne 'None') { throw "Expected SecureString parameter: $paramName" }

    if (-not $AutoGenerate) {
        throw "Missing $paramName. Re-run with -AutoGenerate to create it non-interactively."
    }

    $secretValue = New-SecureRandomBase64 -Bytes 32
    $request = @{
        Name = $paramName
        Description = $item.Description
        Type = 'SecureString'
        Value = $secretValue
        Overwrite = $false
    } | ConvertTo-Json -Compress
    $requestPath = New-TemporaryFile
    try {
        [IO.File]::WriteAllText($requestPath.FullName, $request)
        & aws ssm put-parameter @awsArgs --cli-input-json "file://$($requestPath.FullName)" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Failed to create SSM parameter: $paramName" }
    } finally {
        Remove-Item -LiteralPath $requestPath.FullName -Force
    }
    Write-Host "  [OK] Stored $paramName as a SecureString (value not printed)." -ForegroundColor Green
}

Write-Host "`nAll n8n secrets are present. Existing values were not modified." -ForegroundColor Cyan
