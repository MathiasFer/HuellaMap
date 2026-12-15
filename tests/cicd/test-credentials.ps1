# Tests for scripts/lib/aws-credentials.ps1 (PowerShell 5.1 compatible).
# Run from the repository root or any path: ./tests/cicd/test-credentials.ps1
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $repoRoot 'scripts\lib\aws-credentials.ps1')

$failures = 0

function Assert-True {
    param([bool]$Condition, [string]$Description)
    if ($Condition) {
        Write-Host "PASS: $Description"
    }
    else {
        Write-Host "FAIL: $Description"
        $script:failures++
    }
}

$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("huellamap-cred-test-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp -Force | Out-Null

try {
    $file = Join-Path $tmp 'credentials'

    # 1. Creates a new credentials file with the requested profile.
    Update-AwsProfileCredentials -Path $file -ProfileName 'huellamap-qa' `
        -AccessKeyId 'AKIATESTQA' -SecretAccessKey 'secret-qa-value' -SessionToken 'token-qa-value'
    Assert-True (Test-Path -LiteralPath $file) 'credentials file created'
    $content = Get-Content -LiteralPath $file -Raw
    Assert-True ($content -match [regex]::Escape('[huellamap-qa]')) 'profile section written'
    Assert-True ($content -match [regex]::Escape('aws_access_key_id=AKIATESTQA')) 'access key written'
    Assert-True ($content -match [regex]::Escape('aws_session_token=token-qa-value')) 'session token written'

    # 2. File is UTF-8 without BOM (AWS CLI compatibility).
    $bytes = [System.IO.File]::ReadAllBytes($file)
    $hasBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
    Assert-True (-not $hasBom) 'credentials file has no UTF-8 BOM'

    # 3. Updating replaces the target profile and preserves other profiles.
    Add-Content -LiteralPath $file -Value "`n[other-profile]`naws_access_key_id=OTHERKEY123"
    Update-AwsProfileCredentials -Path $file -ProfileName 'huellamap-qa' `
        -AccessKeyId 'AKIATESTQA2' -SecretAccessKey 'secret-qa-value-2' -SessionToken 'token-qa-value-2'
    $content2 = Get-Content -LiteralPath $file -Raw
    Assert-True ($content2 -match [regex]::Escape('aws_access_key_id=AKIATESTQA2')) 'access key updated in place'
    Assert-True ($content2 -notmatch 'aws_access_key_id=AKIATESTQA(?![0-9])') 'previous access key removed'
    Assert-True ($content2 -match [regex]::Escape('[other-profile]')) 'other profile section preserved'
    Assert-True ($content2 -match [regex]::Escape('aws_access_key_id=OTHERKEY123')) 'other profile value preserved'

    # 4. Assert-CredentialAccount fails closed on mismatches without leaking values.
    $threw = $false
    try {
        Assert-CredentialAccount -ExpectedAccountId '111122223333' -ActualAccountId '444455556666' -Context 'test'
    }
    catch {
        $threw = $true
        Assert-True ($_.Exception.Message -match 'mismatch') 'mismatch error message explains the failure'
    }
    Assert-True $threw 'account mismatch throws'

    $threw2 = $false
    try {
        Assert-CredentialAccount -ExpectedAccountId '111122223333' -ActualAccountId '111122223333' -Context 'test'
    }
    catch {
        $threw2 = $true
    }
    Assert-True (-not $threw2) 'matching account does not throw'

    $threw3 = $false
    try {
        Assert-CredentialAccount -ExpectedAccountId '' -ActualAccountId '111122223333' -Context 'test'
    }
    catch {
        $threw3 = $true
    }
    Assert-True $threw3 'empty expected account throws'

    # 5. Helper functions never emit secret values to the output stream.
    $captured = (& {
        Update-AwsProfileCredentials -Path (Join-Path $tmp 'separate-credentials') -ProfileName 'p' `
            -AccessKeyId 'AKIASECRETVALUE' -SecretAccessKey 'SUPERSECRETVALUE' -SessionToken 'TOKENSECRETVALUE'
    } *>&1 | Out-String)
    Assert-True ($captured -notmatch 'SUPERSECRETVALUE') 'no secret access key in script output'
    Assert-True ($captured -notmatch 'TOKENSECRETVALUE') 'no session token in script output'

    # 6. Get-AwsProfileCredentials reads back what Update-AwsProfileCredentials wrote.
    $readBack = Get-AwsProfileCredentials -Path $file -ProfileName 'huellamap-qa'
    Assert-True ($readBack.AccessKeyId -eq 'AKIATESTQA2') 'profile read returns the stored access key id'
    Assert-True ($readBack.SecretAccessKey -eq 'secret-qa-value-2') 'profile read returns the stored secret access key'
    Assert-True ($readBack.SessionToken -eq 'token-qa-value-2') 'profile read returns the stored session token'

    $threwRead = $false
    try {
        Get-AwsProfileCredentials -Path (Join-Path $tmp 'does-not-exist') -ProfileName 'x' | Out-Null
    }
    catch {
        $threwRead = $true
        Assert-True ($_.Exception.Message -match 'not found') 'missing credentials file error names the file'
    }
    Assert-True $threwRead 'reading a missing credentials file throws'

    $partialFile = Join-Path $tmp 'partial-credentials'
    Set-Content -LiteralPath $partialFile -Value @('[p]', 'aws_access_key_id=ONLYKEY') -Encoding Ascii
    $threwPartial = $false
    try {
        Get-AwsProfileCredentials -Path $partialFile -ProfileName 'p' | Out-Null
    }
    catch {
        $threwPartial = $true
        Assert-True ($_.Exception.Message -match 'aws_secret_access_key') 'incomplete profile error names the missing key'
    }
    Assert-True $threwPartial 'reading a profile with a missing key throws'

    $threwAbsent = $false
    try {
        Get-AwsProfileCredentials -Path $file -ProfileName 'absent-profile' | Out-Null
    }
    catch {
        $threwAbsent = $true
    }
    Assert-True $threwAbsent 'reading an absent profile throws'

    # 7. refresh-aws-credentials.ps1 -FromProfile -Scope both: `gh secret set`
    #    receives each secret on stdin and never in argv (stubbed aws/gh).
    $targets = Get-Content -LiteralPath (Join-Path $repoRoot 'infrastructure/terraform/environments/targets.json') -Raw | ConvertFrom-Json
    $qaAccount = $targets.qa.account_id
    $stubDir = Join-Path $tmp 'bin'
    New-Item -ItemType Directory -Path $stubDir -Force | Out-Null
    $runningOnWindows = [System.Environment]::OSVersion.Platform -eq [System.PlatformID]::Win32NT
    if ($runningOnWindows) {
        $awsStub = Join-Path $stubDir 'aws.cmd'
        [System.IO.File]::WriteAllText(
            $awsStub,
            "@echo off`r`n>>`"%AWS_ARGV_LOG%`" echo %*`r`nif `"%1`"==`"sts`" (`r`n  echo $qaAccount`r`n  exit /b 0`r`n)`r`nexit /b 1`r`n",
            [System.Text.Encoding]::ASCII
        )
        $ghStub = Join-Path $stubDir 'gh.cmd'
        [System.IO.File]::WriteAllText(
            $ghStub,
            "@echo off`r`n>>`"%GH_ARGV_LOG%`" echo %*`r`nsetlocal enabledelayedexpansion`r`n:gh_read_loop`r`nset `"gh_line=`"`r`nset /p gh_line= || goto :gh_done`r`n>>`"%GH_STDIN_LOG%`" echo(!gh_line!`r`ngoto :gh_read_loop`r`n:gh_done`r`nexit /b 0`r`n",
            [System.Text.Encoding]::ASCII
        )
    }
    else {
        $awsStub = Join-Path $stubDir 'aws'
        $awsStubContent = @'
#!/bin/sh
printf '%s\n' "$*" >> "$AWS_ARGV_LOG"
if [ "$1" = "sts" ] && [ "$2" = "get-caller-identity" ]; then
    printf '%s\n' "__QA_ACCOUNT__"
    exit 0
fi
exit 1
'@
        [System.IO.File]::WriteAllText(
            $awsStub,
            ($awsStubContent.Replace('__QA_ACCOUNT__', $qaAccount) -replace "`r`n|`r", "`n") + "`n",
            [System.Text.Encoding]::ASCII
        )

        $ghStub = Join-Path $stubDir 'gh'
        $ghStubContent = @'
#!/bin/sh
printf '%s\n' "$*" >> "$GH_ARGV_LOG"
while IFS= read -r line; do
    printf '%s\n' "$line" >> "$GH_STDIN_LOG"
done
exit 0
'@
        [System.IO.File]::WriteAllText(
            $ghStub,
            ($ghStubContent -replace "`r`n|`r", "`n") + "`n",
            [System.Text.Encoding]::ASCII
        )
        & chmod +x $awsStub $ghStub
        if ($LASTEXITCODE -ne 0) {
            throw 'Could not make the AWS and GitHub CLI test stubs executable.'
        }
        foreach ($stub in @($awsStub, $ghStub)) {
            $stubBytes = [System.IO.File]::ReadAllBytes($stub)
            Assert-True (-not ($stubBytes -contains 13)) "Linux stub has LF-only line endings ($([System.IO.Path]::GetFileName($stub)))"
            Assert-True (([System.Text.Encoding]::ASCII.GetString($stubBytes)).StartsWith("#!/bin/sh`n")) "Linux stub has a valid shell shebang ($([System.IO.Path]::GetFileName($stub)))"
            & test -x $stub
            Assert-True ($LASTEXITCODE -eq 0) "Linux stub is executable ($([System.IO.Path]::GetFileName($stub)))"
        }
    }

    $previousPath = $env:PATH
    $previousCredFile = $env:AWS_SHARED_CREDENTIALS_FILE
    $previousAwsArgvLog = $env:AWS_ARGV_LOG
    $previousArgvLog = $env:GH_ARGV_LOG
    $previousStdinLog = $env:GH_STDIN_LOG
    $awsArgvLog = Join-Path $tmp 'aws-argv.log'
    $ghArgvLog = Join-Path $tmp 'gh-argv.log'
    $ghStdinLog = Join-Path $tmp 'gh-stdin.log'
    $sandboxCredFile = Join-Path $tmp 'refreshed-credentials'
    try {
        $env:PATH = "$stubDir$([System.IO.Path]::PathSeparator)$previousPath"
        # Seed the sandbox with the profile the refresh reads via -FromProfile.
        Copy-Item -LiteralPath $file -Destination $sandboxCredFile
        $env:AWS_SHARED_CREDENTIALS_FILE = $sandboxCredFile
        $env:AWS_ARGV_LOG = $awsArgvLog
        $env:GH_ARGV_LOG = $ghArgvLog
        $env:GH_STDIN_LOG = $ghStdinLog

        $resolvedAws = Get-Command aws -ErrorAction SilentlyContinue
        $resolvedGh = Get-Command gh -ErrorAction SilentlyContinue
        $pathComparison = if ($runningOnWindows) {
            [System.StringComparison]::OrdinalIgnoreCase
        }
        else {
            [System.StringComparison]::Ordinal
        }
        $awsResolvesToStub = $false
        $ghResolvesToStub = $false
        if ($resolvedAws) {
            $awsResolvesToStub = [string]::Equals(
                [System.IO.Path]::GetFullPath($resolvedAws.Source),
                [System.IO.Path]::GetFullPath($awsStub),
                $pathComparison
            )
        }
        if ($resolvedGh) {
            $ghResolvesToStub = [string]::Equals(
                [System.IO.Path]::GetFullPath($resolvedGh.Source),
                [System.IO.Path]::GetFullPath($ghStub),
                $pathComparison
            )
        }
        Assert-True $awsResolvesToStub 'AWS stub takes precedence over any installed AWS CLI'
        Assert-True $ghResolvesToStub 'GitHub CLI stub takes precedence over any installed GitHub CLI'

        $refreshScript = Join-Path $repoRoot 'scripts\refresh-aws-credentials.ps1'
        $refreshOk = $false
        $refreshError = ''
        $refreshOut = ''
        if ($awsResolvesToStub -and $ghResolvesToStub) {
            try {
                $refreshOut = (& { & $refreshScript -Environment qa -FromProfile -Scope both } *>&1 | Out-String)
                $refreshOk = $true
            }
            catch {
                $refreshError = $_.Exception.Message
            }
        }
        else {
            $refreshError = 'Test stubs were not resolved; refusing to run against installed CLIs.'
        }
        Assert-True $refreshOk "refresh -FromProfile -Scope both completes ($refreshError)"

        if ($refreshOk) {
            Assert-True ($refreshOut -notmatch 'secret-qa-value-2') 'refresh output never prints the secret access key'
            Assert-True ($refreshOut -notmatch 'token-qa-value-2') 'refresh output never prints the session token'

            Assert-True (Test-Path -LiteralPath $sandboxCredFile) 'refresh writes the sandboxed credentials file'
            $refreshed = Get-AwsProfileCredentials -Path $sandboxCredFile -ProfileName 'huellamap-qa'
            Assert-True ($refreshed.AccessKeyId -eq 'AKIATESTQA2') 'refreshed profile keeps the access key id'

            Assert-True (Test-Path -LiteralPath $awsArgvLog) 'AWS stub was invoked'
            $awsCalls = Get-Content -LiteralPath $awsArgvLog -Raw -ErrorAction SilentlyContinue
            Assert-True ($awsCalls -match 'sts get-caller-identity') 'AWS caller identity was resolved by the stub'

            Assert-True (Test-Path -LiteralPath $ghArgvLog) 'gh was invoked'
            $argvLog = Get-Content -LiteralPath $ghArgvLog -Raw -ErrorAction SilentlyContinue
            Assert-True ($argvLog -match [regex]::Escape('secret set AWS_ACCESS_KEY_ID --env qa')) 'gh argv sets the access key secret name'
            Assert-True ($argvLog -match [regex]::Escape('secret set AWS_SECRET_ACCESS_KEY --env qa')) 'gh argv sets the secret key secret name'
            Assert-True ($argvLog -match [regex]::Escape('secret set AWS_SESSION_TOKEN --env qa')) 'gh argv sets the session token secret name'
            Assert-True ($argvLog -notmatch 'secret-qa-value-2') 'gh argv never contains the secret access key'
            Assert-True ($argvLog -notmatch 'token-qa-value-2') 'gh argv never contains the session token'

            Assert-True (Test-Path -LiteralPath $ghStdinLog) 'gh received stdin'
            $stdinLog = Get-Content -LiteralPath $ghStdinLog -Raw -ErrorAction SilentlyContinue
            Assert-True ($stdinLog -match 'AKIATESTQA2') 'gh stdin carries the access key id'
            Assert-True ($stdinLog -match 'secret-qa-value-2') 'gh stdin carries the secret access key'
            Assert-True ($stdinLog -match 'token-qa-value-2') 'gh stdin carries the session token'
        }
    }
    finally {
        $env:PATH = $previousPath
        if ($null -eq $previousCredFile) { Remove-Item Env:AWS_SHARED_CREDENTIALS_FILE -ErrorAction SilentlyContinue }
        else { $env:AWS_SHARED_CREDENTIALS_FILE = $previousCredFile }
        if ($null -eq $previousAwsArgvLog) { Remove-Item Env:AWS_ARGV_LOG -ErrorAction SilentlyContinue }
        else { $env:AWS_ARGV_LOG = $previousAwsArgvLog }
        if ($null -eq $previousArgvLog) { Remove-Item Env:GH_ARGV_LOG -ErrorAction SilentlyContinue }
        else { $env:GH_ARGV_LOG = $previousArgvLog }
        if ($null -eq $previousStdinLog) { Remove-Item Env:GH_STDIN_LOG -ErrorAction SilentlyContinue }
        else { $env:GH_STDIN_LOG = $previousStdinLog }
    }
}
finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

if ($failures -gt 0) {
    Write-Host "$failures credential assertion(s) failed."
    exit 1
}

Write-Host 'All credential assertions passed.'
exit 0
