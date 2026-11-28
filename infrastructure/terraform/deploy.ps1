<#
.SYNOPSIS
    Single execution entrypoint for the HuellaMap Terraform stack.

.DESCRIPTION
    Runs every Terraform operation with the environment specific backend
    configuration, variable file and initialization data directory.

    - The stack code under stacks\platform is identical for QA and PROD.
    - Only environments\<environment>\backend.hcl and env.tfvars differ.
    - The AWS account is validated before init, plan, apply, output or destroy.
    - Credentials are never printed and never stored by this script.
    - The bootstrap directory is never touched by the formatting action.

.EXAMPLE
    .\deploy.ps1 -Environment qa -Action plan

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

    [switch]$Json,

    [switch]$ConfirmDestroy
)

$ErrorActionPreference = "Continue"
$LASTEXITCODE = 0

$TerraformRoot = $PSScriptRoot
$StackDir = Join-Path $TerraformRoot "stacks\platform"
$EnvironmentDir = Join-Path $TerraformRoot ("environments\" + $Environment)

$RelativeEnvironment = "../../environments/$Environment"
$VarFile = "$RelativeEnvironment/env.tfvars"
$BackendFile = "$RelativeEnvironment/backend.hcl"
$PlanFile = "$RelativeEnvironment/$Environment.tfplan"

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

    if ($LASTEXITCODE -ne 0) {
        throw "$Step failed with exit code $LASTEXITCODE."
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
        [string]$Region
    )

    $env:AWS_REGION = $Region
    $env:AWS_DEFAULT_REGION = $Region

    if ($null -eq (Get-Command aws -ErrorAction SilentlyContinue)) {
        throw "AWS CLI was not found in PATH."
    }

    $callerAccountId = aws sts get-caller-identity --query Account --output text

    if ($LASTEXITCODE -ne 0) {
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
    Assert-TerraformInstalled

    $requiresBackend = @("init", "plan", "apply", "output", "destroy") -contains $Action

    $env:TF_DATA_DIR = Join-Path $EnvironmentDir ".terraform"

    if ($requiresBackend) {
        $backendFilePath = Join-Path $EnvironmentDir "backend.hcl"
        $varFilePath = Join-Path $EnvironmentDir "env.tfvars"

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

        $callerAccountId = Assert-Account -ExpectedAccountId $expectedAccountId -Region $backendRegion

        Write-Host "Environment : $Environment"
        Write-Host "Account    : $callerAccountId"
        Write-Host "Region     : $backendRegion"
        Write-Host "State key  : $backendStateKey"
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
            terraform plan "-var-file=$VarFile" "-out=$PlanFile"
            Assert-LastExit "terraform plan"

            Write-Host "Plan stored in $PlanFile"
        }

        "apply" {
            terraform plan "-var-file=$VarFile" "-out=$PlanFile"
            Assert-LastExit "terraform plan"

            terraform apply $PlanFile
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
    Pop-Location
}
