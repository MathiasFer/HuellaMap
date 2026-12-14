<#
.SYNOPSIS
    Refresh HuellaMap AWS credentials for local use and/or GitHub environments.

.DESCRIPTION
    Reads AWS Academy credentials (from -FromProfile against the existing local
    profile, from environment variables when available, otherwise through
    masked prompts), validates them against the expected account with STS, then:
      - always updates the local shared credentials file for the profile, and
      - with -Scope both, also updates the GitHub environment secrets
        AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_SESSION_TOKEN via
        `gh secret set --env` with the value piped on stdin (secrets never
        appear in process argv or in GitHub's plaintext secrets API).

    Runs in the repository root so `gh` can resolve {owner}/{repo}.

.PARAMETER Environment
    Target environment: qa or prod.

.PARAMETER Scope
    local - only the local credentials file (no gh required).
    both  - local file and GitHub environment secrets (default).

.PARAMETER FromProfile
    Reuse the credentials already stored in the local profile instead of
    prompting or reading environment variables. STS still validates them
    against the expected account before anything is written.

.PARAMETER AwsProfile
    Local profile name. Defaults to huellamap-<environment>.

.PARAMETER GitHubEnvironment
    GitHub environment name. Defaults to <environment>.

.EXAMPLE
    ./scripts/refresh-aws-credentials.ps1 -Environment qa -FromProfile -Scope both
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('qa', 'prod')]
    [string]$Environment,

    [ValidateSet('local', 'both')]
    [string]$Scope = 'both',

    [switch]$FromProfile,

    [string]$AwsProfile = '',

    [string]$GitHubEnvironment = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'lib\aws-credentials.ps1')

$targets = Get-Content -LiteralPath (Join-Path $PSScriptRoot '../infrastructure/terraform/environments/targets.json') -Raw | ConvertFrom-Json
$expectedAccount = $targets.$Environment.account_id
if ($expectedAccount -notmatch '^[0-9]{12}$') { throw "Invalid account for $Environment in targets.json." }
if (-not $AwsProfile) { $AwsProfile = "huellamap-$Environment" }
if (-not $GitHubEnvironment) { $GitHubEnvironment = $Environment }

function Read-SecretValue {
    param([string]$Prompt)
    $secure = Read-Host -Prompt $Prompt -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

function Get-CandidateCredentials {
    if ($env:AWS_ACCESS_KEY_ID -and $env:AWS_SECRET_ACCESS_KEY -and $env:AWS_SESSION_TOKEN) {
        return @{
            AccessKeyId     = $env:AWS_ACCESS_KEY_ID
            SecretAccessKey = $env:AWS_SECRET_ACCESS_KEY
            SessionToken    = $env:AWS_SESSION_TOKEN
        }
    }
    return @{
        AccessKeyId     = (Read-SecretValue 'AWS access key id')
        SecretAccessKey = (Read-SecretValue 'AWS secret access key')
        SessionToken    = (Read-SecretValue 'AWS session token')
    }
}

function Test-CandidateCredentials {
    param(
        [hashtable]$Credentials,
        [string]$ExpectedAccountId,
        [string]$Context
    )

    if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
        throw 'AWS CLI was not found in PATH.'
    }

    $previousAccess = $env:AWS_ACCESS_KEY_ID
    $previousSecret = $env:AWS_SECRET_ACCESS_KEY
    $previousToken = $env:AWS_SESSION_TOKEN
    $previousRegion = $env:AWS_DEFAULT_REGION
    $previousProfile = $env:AWS_PROFILE

    $actual = $null
    try {
        $env:AWS_ACCESS_KEY_ID = $Credentials.AccessKeyId
        $env:AWS_SECRET_ACCESS_KEY = $Credentials.SecretAccessKey
        $env:AWS_SESSION_TOKEN = $Credentials.SessionToken
        $env:AWS_DEFAULT_REGION = 'us-east-1'
        Remove-Item Env:AWS_PROFILE -ErrorAction SilentlyContinue

        $ErrorActionPreference = 'Continue'
        try {
            $output = & aws sts get-caller-identity --query Account --output text 2>$null
            $exitCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = 'Stop'
        }

        if ($exitCode -ne 0 -or -not $output) {
            throw "[$Context] Unable to resolve the AWS caller identity with the supplied credentials. They may be expired; renew them in the AWS Academy classroom."
        }
        $actual = ("$output").Trim()
        Assert-CredentialAccount -ExpectedAccountId $ExpectedAccountId -ActualAccountId $actual -Context $Context
    }
    finally {
        if ($null -eq $previousAccess) { Remove-Item Env:AWS_ACCESS_KEY_ID -ErrorAction SilentlyContinue } else { $env:AWS_ACCESS_KEY_ID = $previousAccess }
        if ($null -eq $previousSecret) { Remove-Item Env:AWS_SECRET_ACCESS_KEY -ErrorAction SilentlyContinue } else { $env:AWS_SECRET_ACCESS_KEY = $previousSecret }
        if ($null -eq $previousToken) { Remove-Item Env:AWS_SESSION_TOKEN -ErrorAction SilentlyContinue } else { $env:AWS_SESSION_TOKEN = $previousToken }
        if ($null -eq $previousRegion) { Remove-Item Env:AWS_DEFAULT_REGION -ErrorAction SilentlyContinue } else { $env:AWS_DEFAULT_REGION = $previousRegion }
        if ($null -eq $previousProfile) { Remove-Item Env:AWS_PROFILE -ErrorAction SilentlyContinue } else { $env:AWS_PROFILE = $previousProfile }
    }

    return $actual
}

$credentialsPath = Get-AwsCredentialsFilePath
if ($FromProfile) {
    $credentials = Get-AwsProfileCredentials -Path $credentialsPath -ProfileName $AwsProfile
}
else {
    $credentials = Get-CandidateCredentials
}
foreach ($name in @('AccessKeyId', 'SecretAccessKey', 'SessionToken')) {
    if ([string]::IsNullOrWhiteSpace([string]$credentials[$name])) {
        throw "AWS credential part '$name' is empty."
    }
}

$actualAccount = Test-CandidateCredentials -Credentials $credentials -ExpectedAccountId $expectedAccount -Context $Environment

Update-AwsProfileCredentials -Path $credentialsPath `
    -ProfileName $AwsProfile `
    -AccessKeyId $credentials.AccessKeyId `
    -SecretAccessKey $credentials.SecretAccessKey `
    -SessionToken $credentials.SessionToken
Write-Host "Local credentials updated: profile '$AwsProfile' in $credentialsPath (account $actualAccount)."

if ($Scope -eq 'local') {
    Write-Host "Scope 'local': GitHub environment secrets were not touched."
    exit 0
}

if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    throw "GitHub CLI (gh) is required for -Scope both. Local credentials were already updated; rerun with -Scope both after installing gh."
}

$secretNames = [ordered]@{
    'AWS_ACCESS_KEY_ID'     = $credentials.AccessKeyId
    'AWS_SECRET_ACCESS_KEY' = $credentials.SecretAccessKey
    'AWS_SESSION_TOKEN'     = $credentials.SessionToken
}

foreach ($secretName in $secretNames.Keys) {
    # `gh secret set` without --body reads the value from stdin, so the secret
    # never appears in the process command line and GitHub stores it encrypted
    # instead of via the plaintext secrets REST API.
    $ErrorActionPreference = 'Continue'
    try {
        [string]$secretNames[$secretName] | & gh secret set $secretName --env $GitHubEnvironment 2>$null | Out-Null
        $ghExit = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = 'Stop'
    }
    if ($ghExit -ne 0) {
        throw "Failed to update GitHub environment secret '$secretName' for environment '$GitHubEnvironment'. Local credentials were already updated; rerun with -Scope both after fixing gh (no secret values were printed)."
    }
}

Write-Host "GitHub environment secrets updated for '$GitHubEnvironment' (account $actualAccount)."
