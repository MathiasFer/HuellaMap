# Shared local AWS credential helpers for HuellaMap scripts (PowerShell 5.1).
#
# Security rules:
# - Secret values are never written to the console, logs, or error messages.
# - The credentials INI file is edited in place as UTF-8 without BOM so that
#   `aws configure set` is never used to pass secrets through process argv.

function Get-AwsCredentialsFilePath {
    if ($env:AWS_SHARED_CREDENTIALS_FILE) {
        return $env:AWS_SHARED_CREDENTIALS_FILE
    }
    return (Join-Path $HOME '.aws\credentials')
}

function Assert-CredentialAccount {
    param(
        [Parameter(Mandatory = $true)][string]$ExpectedAccountId,
        [Parameter(Mandatory = $true)][string]$ActualAccountId,
        [string]$Context = 'aws'
    )

    if ([string]::IsNullOrWhiteSpace($ExpectedAccountId) -or [string]::IsNullOrWhiteSpace($ActualAccountId)) {
        throw "[$Context] AWS account id is empty (expected='$ExpectedAccountId', actual='$ActualAccountId')."
    }
    if ($ActualAccountId -ne $ExpectedAccountId) {
        throw "[$Context] AWS account mismatch: credentials belong to '$ActualAccountId' but '$ExpectedAccountId' is required. Renew the AWS Academy credentials and refresh the environment secrets."
    }
}

function Update-AwsProfileCredentials {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$ProfileName,
        [Parameter(Mandatory = $true)][string]$AccessKeyId,
        [Parameter(Mandatory = $true)][string]$SecretAccessKey,
        [Parameter(Mandatory = $true)][string]$SessionToken
    )

    $sectionHeader = "[$ProfileName]"
    $existing = @()
    if (Test-Path -LiteralPath $Path) {
        $existing = @(Get-Content -LiteralPath $Path -ErrorAction Stop)
    }

    $result = New-Object System.Collections.Generic.List[string]
    $inTargetSection = $false
    $replaced = $false

    foreach ($line in $existing) {
        if ($line -match '^\s*\[(.+)\]\s*$') {
            if ($Matches[1] -eq $ProfileName) {
                if (-not $replaced) {
                    $result.Add($sectionHeader)
                    $result.Add("aws_access_key_id=$AccessKeyId")
                    $result.Add("aws_secret_access_key=$SecretAccessKey")
                    $result.Add("aws_session_token=$SessionToken")
                    $replaced = $true
                }
                # Drop any duplicate occurrences of the target section.
                $inTargetSection = $true
            }
            else {
                $inTargetSection = $false
                $result.Add($line)
            }
            continue
        }
        if ($inTargetSection) {
            continue
        }
        $result.Add($line)
    }

    if (-not $replaced) {
        if ($result.Count -gt 0 -and $result[$result.Count - 1] -ne '') {
            $result.Add('')
        }
        $result.Add($sectionHeader)
        $result.Add("aws_access_key_id=$AccessKeyId")
        $result.Add("aws_secret_access_key=$SecretAccessKey")
        $result.Add("aws_session_token=$SessionToken")
    }

    $directory = Split-Path -Parent $Path
    if ($directory -and -not (Test-Path -LiteralPath $directory)) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
    }

    # UTF-8 without BOM: the AWS CLI reads plain UTF-8/ASCII INI files.
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, (($result -join "`n") + "`n"), $utf8NoBom)
}

function Get-AwsProfileCredentials {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$ProfileName
    )

    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Credentials file '$Path' not found; cannot read profile '$ProfileName'."
    }

    $lines = @(Get-Content -LiteralPath $Path -ErrorAction Stop)
    $inTargetSection = $false
    $values = @{}

    foreach ($line in $lines) {
        if ($line -match '^\s*\[(.+)\]\s*$') {
            $inTargetSection = ($Matches[1] -eq $ProfileName)
            continue
        }
        if (-not $inTargetSection) { continue }
        if ($line -match '^\s*([A-Za-z0-9_]+)\s*=\s*(.*)\s*$') {
            $values[$Matches[1]] = $Matches[2]
        }
    }

    foreach ($key in @('aws_access_key_id', 'aws_secret_access_key', 'aws_session_token')) {
        if (-not $values.ContainsKey($key) -or [string]::IsNullOrWhiteSpace([string]$values[$key])) {
            throw "Profile '$ProfileName' in '$Path' is missing '$key'."
        }
    }

    return @{
        AccessKeyId     = [string]$values['aws_access_key_id']
        SecretAccessKey = [string]$values['aws_secret_access_key']
        SessionToken    = [string]$values['aws_session_token']
    }
}
