<#
.SYNOPSIS
    Securely provisions required data infrastructure secrets into AWS Systems Manager Parameter Store.

.DESCRIPTION
    Creates or updates SecureString parameters in AWS Systems Manager Parameter Store for the
    HuellaMap persistent data infrastructure (PostgreSQL admin, Keycloak DB, Reports DB, Elasticsearch).
    Passwords are never committed to git, never stored in Terraform state, and never printed to the console.

.PARAMETER Environment
    Target environment: qa or prod.

.PARAMETER AwsProfile
    AWS CLI profile to use (e.g. huellamap-qa, huellamap-prod).

.PARAMETER AutoGenerate
    Generates cryptographically random 32-character alphanumeric passwords for any unspecified secrets.

.EXAMPLE
    .\scripts\provision-data-secrets.ps1 -Environment qa -AwsProfile huellamap-qa -AutoGenerate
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

function New-SecureRandomPassword {
    param([int]$Length = 32)
    $chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    $bytes = New-Object byte[] $Length
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $result = -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
    return $result
}

$prefix = "/huellamap/$Environment/data"
$expectedAccount = if ($Environment -eq "qa") { "485209667102" } else { "911352156609" }

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) { throw "AWS CLI was not found in PATH." }
if ($AwsProfile) {
    $actualAccount = (& aws sts get-caller-identity --profile $AwsProfile --query Account --output text).Trim()
} else {
    $actualAccount = (& aws sts get-caller-identity --query Account --output text).Trim()
}
if ($LASTEXITCODE -ne 0 -or $actualAccount -ne $expectedAccount) {
    throw "AWS account guard failed: expected $expectedAccount for $Environment, got '$actualAccount'."
}

$secretsToProvision = @(
    @{ Key = "postgres/admin-password"; Description = "PostgreSQL superuser (huellamap_admin) password" },
    @{ Key = "postgres/keycloak-password"; Description = "PostgreSQL role password for Identity Service (Keycloak)" },
    @{ Key = "postgres/reports-password"; Description = "PostgreSQL role password for Reports Service (PostGIS)" },
    @{ Key = "elasticsearch/password"; Description = "Elasticsearch built-in 'elastic' superuser password" },
    @{ Key = "elasticsearch/search-password"; Description = "Restricted Elasticsearch user password for Search Service" }
)

Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "HuellaMap Data Secrets Provisioning" -ForegroundColor Cyan
Write-Host "Environment: $Environment | SSM Prefix: $prefix" -ForegroundColor Cyan
Write-Host "======================================================================" -ForegroundColor Cyan

$awsArgs = @("ssm")
if ($AwsProfile) {
    $awsArgs += @("--profile", $AwsProfile)
}

foreach ($item in $secretsToProvision) {
    $paramName = "$prefix/$($item.Key)"
    Write-Host "`nProcessing: $paramName ($($item.Description))..." -ForegroundColor Yellow

    # Check if parameter already exists
    $checkArgs = $awsArgs + @("get-parameter", "--name", $paramName)
    $existing = $null
    try {
        $existing = & aws @checkArgs 2>$null
    } catch {}

    if ($existing) {
        Write-Host "  Parameter exists. Skipping without overwrite." -ForegroundColor DarkGray
        continue
    }

    $secretValue = ""
    if ($AutoGenerate) {
        $secretValue = New-SecureRandomPassword -Length 32
        Write-Host "  Generated secure 32-character random password." -ForegroundColor Green
    } else {
        $secureInput = Read-Host -Prompt "  Enter password for $paramName (leave blank to auto-generate)" -AsSecureString
        $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureInput)
        $secretValue = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
        if ([string]::IsNullOrEmpty($secretValue)) {
            $secretValue = New-SecureRandomPassword -Length 32
            Write-Host "  No input provided; generated secure 32-character random password." -ForegroundColor Green
        }
    }

    $putArgs = $awsArgs + @(
        "put-parameter",
        "--name", $paramName,
        "--description", $item.Description,
        "--type", "SecureString",
        "--value", $secretValue,
        "--tags", "Key=Project,Value=huellamap", "Key=Environment,Value=$Environment", "Key=Tier,Value=data", "Key=Ticket,Value=HM-21"
    )
    & aws @putArgs | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Failed to write SSM parameter: $paramName"
    }
    Write-Host "  [OK] Successfully stored $paramName in SSM Parameter Store." -ForegroundColor Green
}

Write-Host "`nAll data secrets successfully processed." -ForegroundColor Cyan
