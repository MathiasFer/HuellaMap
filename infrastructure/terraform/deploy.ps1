<#
.SYNOPSIS
    Single execution entrypoint for the HuellaMap Terraform stack.

.DESCRIPTION
    Runs every Terraform operation with the environment specific backend
    configuration, variable file and initialization data directory.

    - environments\targets.json selects the stack of each environment.
    - Only the backend and variable files of environments\<environment> differ.
    - The AWS account is validated before init, plan, apply, output or destroy.
    - Credentials are never printed and never stored by this script.
    - The bootstrap directory is never touched by the formatting action.
    - Without -AwsProfile the default AWS credential chain is used, which keeps
      the GitHub Actions workflow (environment credentials) unchanged.
    - With -AwsProfile both the AWS CLI and Terraform resolve credentials from
      the same named local profile. Conflicting AWS environment variables are
      detected, ignored for the duration of the run and restored afterwards.
    - apply always regenerates the environment plan file and applies exactly
      that saved plan, never a bare configuration.
    - destroy on prod additionally requires -AllowProdDestroy.

.EXAMPLE
    .\deploy.ps1 -Environment qa -Action plan

.EXAMPLE
    .\deploy.ps1 -Environment prod -Action plan -AwsProfile huellamap-prod

.EXAMPLE
    .\deploy.ps1 -Environment qa -Action apply
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("qa", "prod")]
    [string]$Environment,

    [Parameter(Mandatory = $true)]
    [ValidateSet("fmt", "init", "validate", "plan", "apply", "output", "destroy")]
    [string]$Action,

    [switch]$RequireNoDrift,


    [switch]$Json,

    [switch]$ConfirmDestroy,

    [switch]$AllowProdDestroy,

    [string]$AwsProfile
)

$ErrorActionPreference = "Continue"

# NOTE: never assign to $LASTEXITCODE in this script. An assignment would create
# a script scoped shadow, native commands update the session scoped value, and
# Assert-LastExit would then always read 0 and miss Terraform failures.

$TerraformRoot = $PSScriptRoot
$Stack = (Get-Content -LiteralPath (Join-Path $TerraformRoot "environments\targets.json") -Raw | ConvertFrom-Json).$Environment.stack
if ($Stack -notin @("platform", "clean-platform")) { throw "Unknown stack for $Environment in targets.json." }
$FilePrefix = if ($Stack -eq "platform") { "" } else { "$Stack." }
$VarFileName = if ($Stack -eq "platform") { "env.tfvars" } else { "$Stack.tfvars" }
$BackendFileName = "${FilePrefix}backend.hcl"
$StackDir = Join-Path $TerraformRoot "stacks\$Stack"
$EnvironmentDir = Join-Path $TerraformRoot ("environments\" + $Environment)

$RelativeEnvironment = "../../environments/$Environment"
$VarFile = "$RelativeEnvironment/$VarFileName"
$BackendFile = "$RelativeEnvironment/$BackendFileName"
$PlanFile = "$RelativeEnvironment/$Environment.tfplan"

# Session environment variables changed by this script. They are captured
# before the run and restored in the finally block so that a profile based
# execution never leaks into the caller session or into GitHub Actions.
$SessionEnvironmentKeys = @(
    "AWS_PROFILE",
    "AWS_DEFAULT_PROFILE",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_SECURITY_TOKEN",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
    "TF_DATA_DIR"
)

$SavedSessionEnvironment = @{}
foreach ($key in $SessionEnvironmentKeys) {
    $SavedSessionEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, "Process")
}

function Restore-SessionEnvironment {
    foreach ($key in $SessionEnvironmentKeys) {
        [Environment]::SetEnvironmentVariable($key, $SavedSessionEnvironment[$key], "Process")
    }
}

function Use-AwsProfile {
    param([string]$ProfileName)

    $conflicts = @()

    if ($env:AWS_ACCESS_KEY_ID -or $env:AWS_SECRET_ACCESS_KEY -or $env:AWS_SESSION_TOKEN) {
        $conflicts += "AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY/AWS_SESSION_TOKEN"
    }

    if ($env:AWS_PROFILE -and $env:AWS_PROFILE -ne $ProfileName) {
        $conflicts += "AWS_PROFILE=$($env:AWS_PROFILE)"
    }

    if ($env:AWS_DEFAULT_PROFILE -and $env:AWS_DEFAULT_PROFILE -ne $ProfileName) {
        $conflicts += "AWS_DEFAULT_PROFILE=$($env:AWS_DEFAULT_PROFILE)"
    }

    if ($conflicts.Count -gt 0) {
        Write-Warning ("Conflicting AWS environment variables detected ({0}). They are ignored for this execution so that the AWS CLI and Terraform both use profile '{1}'. The variables are restored when deploy.ps1 finishes." -f ($conflicts -join ", "), $ProfileName)
    }

    foreach ($key in @("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN")) {
        [Environment]::SetEnvironmentVariable($key, $null, "Process")
    }

    $env:AWS_PROFILE = $ProfileName
    $env:AWS_DEFAULT_PROFILE = $ProfileName
}

function Get-ConfigValue {
    param(
        [string]$Path,
        [string]$Name
    )

    if (-not (Test-Path -LiteralPath $Path)) {
        return $null
    }

    $line = Select-String -LiteralPath $Path -Pattern ("^\s*" + $Name + "\s*=\s*""([^""]+)""") | Select-Object -First 1

    if ($null -eq $line) {
        return $null
    }

    return $line.Matches[0].Groups[1].Value
}

function Assert-LastExit {
    param([string]$Step)

    if (${global:LASTEXITCODE} -ne 0) {
        throw "$Step failed with exit code ${global:LASTEXITCODE}."
    }
}

function Assert-TerraformInstalled {
    if ($null -eq (Get-Command terraform -ErrorAction SilentlyContinue)) {
        throw "Terraform was not found in PATH."
    }
}

function Assert-Account {
    param(
        [string]$ExpectedAccountId,
        [string]$Region,
        [string]$Profile
    )

    $env:AWS_REGION = $Region
    $env:AWS_DEFAULT_REGION = $Region

    if ($null -eq (Get-Command aws -ErrorAction SilentlyContinue)) {
        throw "AWS CLI was not found in PATH."
    }

    if ($Profile) {
        $callerAccountId = aws sts get-caller-identity --profile $Profile --query Account --output text
    }
    else {
        $callerAccountId = aws sts get-caller-identity --query Account --output text
    }

    if ($LASTEXITCODE -ne 0 -or -not $callerAccountId) {
        throw "Unable to resolve the AWS caller identity. Verify that valid AWS credentials are configured and have not expired."
    }

    $callerAccountId = ("$callerAccountId").Trim()

    if ($callerAccountId -ne $ExpectedAccountId) {
        $message = "AWS account mismatch: the active credentials belong to account {0} but {1} expects {2}. Renew the AWS Academy credentials or switch the profile before continuing." -f $callerAccountId, $Environment, $ExpectedAccountId
        throw $message
    }

    return $callerAccountId
}

function Assert-EnvironmentFiles {
    param(
        [string]$BackendFilePath,
        [string]$VarFilePath
    )

    if (-not (Test-Path -LiteralPath $StackDir)) {
        throw "Stack directory not found: $StackDir"
    }

    if (-not (Test-Path -LiteralPath $VarFilePath)) {
        $message = "Missing {0}. Copy env.tfvars.example to env.tfvars and complete it after running the HM-15 bootstrap in the target account." -f $VarFilePath
        throw $message
    }

    if (-not (Test-Path -LiteralPath $BackendFilePath)) {
        $message = "Missing {0}. Copy backend.hcl.example to backend.hcl and replace the placeholder account ID after running the HM-15 bootstrap in the target account." -f $BackendFilePath
        throw $message
    }
}

if (-not (Test-Path -LiteralPath $StackDir)) {
    [Console]::Error.WriteLine("ERROR: Stack directory not found: $StackDir")
    exit 1
}

Push-Location $StackDir

try {
    if ($AwsProfile) {
        Use-AwsProfile -ProfileName $AwsProfile
    }

    Assert-TerraformInstalled

    $requiresBackend = @("init", "plan", "apply", "output", "destroy") -contains $Action

    $env:TF_DATA_DIR = Join-Path $EnvironmentDir ".terraform"

    if ($requiresBackend) {
        $backendFilePath = Join-Path $EnvironmentDir $BackendFileName
        $varFilePath = Join-Path $EnvironmentDir $VarFileName

        Assert-EnvironmentFiles -BackendFilePath $backendFilePath -VarFilePath $varFilePath

        $backendBucket = Get-ConfigValue -Path $backendFilePath -Name "bucket"
        $backendRegion = Get-ConfigValue -Path $backendFilePath -Name "region"
        $backendStateKey = Get-ConfigValue -Path $backendFilePath -Name "key"
        $varRegion = Get-ConfigValue -Path $varFilePath -Name "aws_region"
        $varEnvironment = Get-ConfigValue -Path $varFilePath -Name "environment"
        $expectedAccountId = Get-ConfigValue -Path $varFilePath -Name "expected_account_id"

        if ($varEnvironment -ne $Environment) {
            $message = "env.tfvars declares environment '{0}' but this execution targets '{1}'." -f $varEnvironment, $Environment
            throw $message
        }

        if ([string]::IsNullOrWhiteSpace($expectedAccountId)) {
            throw "expected_account_id is not defined in $varFilePath."
        }

        if ($backendBucket -match "-tfstate-([0-9]{12})-") {
            if ($Matches[1] -ne $expectedAccountId) {
                $message = "backend.hcl bucket belongs to account {0} but expected_account_id is {1}." -f $Matches[1], $expectedAccountId
                throw $message
            }
        }

        if ($null -ne $backendRegion -and $null -ne $varRegion -and $backendRegion -ne $varRegion) {
            $message = "backend.hcl region '{0}' does not match aws_region '{1}' in env.tfvars." -f $backendRegion, $varRegion
            throw $message
        }

        $callerAccountId = Assert-Account -ExpectedAccountId $expectedAccountId -Region $backendRegion -Profile $AwsProfile

        Write-Host "Environment : $Environment"
        Write-Host "Account    : $callerAccountId"
        Write-Host "Region     : $backendRegion"
        Write-Host "State key  : $backendStateKey"
        Write-Host "AWS profile: $(if ($AwsProfile) { $AwsProfile } else { 'default credential chain' })"
        Write-Host "Action     : $Action"
        Write-Host ""
    }

    switch ($Action) {

        "fmt" {
            terraform fmt -recursive . ../../modules
            Assert-LastExit "terraform fmt"
        }

        "init" {
            terraform init -reconfigure "-backend-config=$BackendFile"
            Assert-LastExit "terraform init"
        }

        "validate" {
            terraform validate
            Assert-LastExit "terraform validate"
        }

        "plan" {
            if ($RequireNoDrift) {
                terraform plan -input=false "-var-file=$VarFile" "-out=$PlanFile" | Out-Null
                Assert-LastExit "terraform plan"
                $planJson = terraform show -json $PlanFile
                Assert-LastExit "terraform show"
                $planJson | python3 (Join-Path $PSScriptRoot "../../scripts/check-terraform-plan.py")
                Assert-LastExit "whole-stack drift check"
            }
            else {
                terraform plan "-var-file=$VarFile" "-out=$PlanFile"
                Assert-LastExit "terraform plan"
            }
            Write-Host "Plan stored in $PlanFile"
        }

        "apply" {
            terraform plan "-var-file=$VarFile" "-out=$PlanFile"
            Assert-LastExit "terraform plan"

            if (-not (Test-Path -LiteralPath $PlanFile)) {
                throw "Plan file was not created: $PlanFile"
            }

            $savedPlan = (Resolve-Path -LiteralPath $PlanFile).Path
            $environmentPath = (Resolve-Path -LiteralPath $EnvironmentDir).Path

            if (-not $savedPlan.StartsWith($environmentPath, [System.StringComparison]::OrdinalIgnoreCase)) {
                throw "Plan file $savedPlan does not belong to environment $Environment."
            }

            Write-Host "Applying saved plan: $savedPlan"
            terraform apply -input=false $savedPlan
            Assert-LastExit "terraform apply"
        }

        "output" {
            if ($Json) {
                terraform output -json
            }
            else {
                terraform output
            }

            Assert-LastExit "terraform output"
        }

        "destroy" {
            if (-not $ConfirmDestroy) {
                throw "Refusing to destroy without -ConfirmDestroy. Destruction also requires explicit authorization."
            }

            if ($Environment -eq "prod" -and -not $AllowProdDestroy) {
                throw "Refusing to destroy production. Production destruction requires -ConfirmDestroy and -AllowProdDestroy, plus explicit authorization."
            }

            terraform destroy "-var-file=$VarFile"
            Assert-LastExit "terraform destroy"
        }
    }

    exit 0
}
catch {
    [Console]::Error.WriteLine("ERROR: " + $_.Exception.Message)
    exit 1
}
finally {
    Restore-SessionEnvironment
    Pop-Location
}
