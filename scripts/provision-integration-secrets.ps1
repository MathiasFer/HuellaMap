<#
.SYNOPSIS
    Keeps the secrets of the new QA services encrypted on this computer, and later sends them to Parameter Store.

.DESCRIPTION
    Nobody can generate these values, so the owner stores them (docs/qa-migration-session-2.md):

      deduplication/url               Transaction pooler of Supabase, port 6543
      deduplication/migration-url     Session pooler of Supabase, port 5432
      deduplication/database-ca-pem   Certificate file of the Supabase project
      scraper/session                 Session file exported by Cookie-Editor. Only the cookies of facebook.com are kept
      scraper/sources                 List of authorized sources, like services/scraper-service/sources.example.json
      enrichment/groq-api-key         Optional. Without it Enrichment uses local rules

    Save     asks for the hidden value, or reads -File. It checks the format, adds the TLS options to the database addresses, and saves it
             encrypted for this Windows user. It does not use the network.
    Check    checks every saved value. It does not use the network.
    Publish  sends them to /huellamap/qa/ as SecureString. It needs authorization, because it changes AWS.

    -Without scraper leaves both Scraper values for later, because session 2A does not have that service. They are not read or sent.

    No value is printed, passed as an argument of a program, or repeated in an error.

.EXAMPLE
    .\scripts\provision-integration-secrets.ps1 -Action Save -Name deduplication/url
.EXAMPLE
    .\scripts\provision-integration-secrets.ps1 -Action Save -Name scraper/session -File D:\private\session.json
.EXAMPLE
    .\scripts\provision-integration-secrets.ps1 -Action Publish -Account 190932707962 -AwsProfile huellamap-qa-v2
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Save', 'Check', 'Publish')][string]$Action,
    [ValidateSet('deduplication/url', 'deduplication/migration-url', 'deduplication/database-ca-pem', 'scraper/session', 'scraper/sources',
        'enrichment/groq-api-key')][string]$Name,
    [string]$File,
    [string]$Folder = (Join-Path $env:USERPROFILE '.huellamap-backup\integration'),
    [string]$Account,
    [string]$AwsProfile,
    [ValidateSet('scraper')][string]$Without,
    [switch]$Replace
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$required = 'deduplication/url', 'deduplication/migration-url', 'deduplication/database-ca-pem', 'scraper/session', 'scraper/sources'
$names = $required + 'enrichment/groq-api-key'
if ($Without) { $required, $names = @($required -notlike "$Without/*"), @($names -notlike "$Without/*") }
$files = 'deduplication/database-ca-pem', 'scraper/session', 'scraper/sources'
$tls = 'sslmode=verify-full&sslrootcert=/tmp/database-ca.pem'
$pattern = '^postgres(?:ql)?://(?<user>[^:@/?#\s]+):(?<password>[^:@/?#\s]+)@(?<host>[a-z0-9.-]+\.pooler\.supabase\.com):(?<port>\d+)/(?<database>[A-Za-z0-9_]+)(?:\?(?<options>\S*))?$'

function ConvertTo-Plain([Security.SecureString]$Value) { (New-Object Net.NetworkCredential('', $Value)).Password }

function Read-Json([string]$Text) {
    # The error of the parser can quote the text.
    try { $rows = $Text | ConvertFrom-Json } catch { throw 'It is not valid JSON' }
    return , @($rows | ForEach-Object { $_ })
}

function Get-Field($Row, [string]$Field) { if ($Row.PSObject.Properties[$Field]) { $Row.$Field } }

function Format-Secret([string]$Secret, [string]$Value) {
    <# The checked value, as the task needs it. #>
    $Value = $Value.Trim().TrimStart([char]0xFEFF)
    if (-not $Value) { throw 'It is empty' }
    if ($Secret -like 'deduplication/*url') {
        if ($Value -notmatch $pattern) {
            throw 'Expected postgresql://user:password@<name>.pooler.supabase.com:<port>/postgres. Special characters of the password must be URL encoded'
        }
        $port = if ($Secret -eq 'deduplication/url') { '6543' } else { '5432' }
        if ($Matches['port'] -ne $port) { throw "This address needs port $port" }
        if ($Matches['password'] -match 'YOUR|\[|\]') { throw 'Replace the placeholder of the password' }
        if ($Matches.ContainsKey('options') -and $Matches['options'] -and $Matches['options'] -ne $tls) { throw 'Remove the options after "?". This program adds those of TLS' }
        return ($Value -split '\?')[0] + '?' + $tls
    }
    if ($Secret -eq 'deduplication/database-ca-pem') {
        if ($Value -match 'PRIVATE KEY') { throw 'This file has a private key. Only the public certificate is needed' }
        $blocks = [regex]::Matches($Value, '-----BEGIN CERTIFICATE-----\s*([A-Za-z0-9+/=\s]+?)\s*-----END CERTIFICATE-----')
        if ($blocks.Count -eq 0) { throw 'It is not a PEM certificate' }
        foreach ($block in $blocks) {
            try { $certificate = New-Object Security.Cryptography.X509Certificates.X509Certificate2(, [Convert]::FromBase64String(($block.Groups[1].Value -replace '\s'))) }
            catch { throw 'The certificate cannot be read' }
            if ($certificate.NotAfter -lt (Get-Date)) { throw 'The certificate expired' }
        }
        return ($blocks | ForEach-Object { $_.Value -replace "`r" }) -join "`n"
    }
    if ($Secret -eq 'scraper/session') {
        $kept = @()
        foreach ($row in (Read-Json $Value)) {
            $domain = [string](Get-Field $row 'domain')
            if (-not $domain -or $null -eq (Get-Field $row 'name') -or $null -eq (Get-Field $row 'value')) { throw 'Every cookie needs name, value and domain' }
            if ($domain -notmatch '(^|\.)facebook\.com$') { continue }
            $cookie = [ordered]@{}
            foreach ($field in 'name', 'value', 'domain', 'path', 'secure', 'httpOnly', 'sameSite', 'expirationDate') {
                if ($null -ne (Get-Field $row $field)) { $cookie[$field] = $row.$field }
            }
            $kept += [pscustomobject]$cookie
        }
        foreach ($needed in 'c_user', 'xs') {
            $match = @($kept | Where-Object { $_.name -eq $needed })
            if (-not $match) { throw "The session has no $needed cookie: sign in and export it again" }
            $expires = Get-Field $match[0] 'expirationDate'
            if ($expires -and [double]$expires -lt [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) { throw 'The session expired: sign in and export it again' }
        }
        return ConvertTo-Json -InputObject $kept -Compress
    }
    if ($Secret -eq 'scraper/sources') {
        $rows = Read-Json $Value
        if ($rows.Count -eq 0) { throw 'It needs one source' }
        $today = (Get-Date).Date
        foreach ($row in $rows) {
            $fields = @($row.PSObject.Properties.Name | Sort-Object) -join ','
            if ($fields -ne 'approved_on,basis,expires_on,url,visibility') { throw 'Each source needs exactly url, visibility, basis, approved_on and expires_on' }
            if ($row.url -notmatch '^https://www\.facebook\.com/groups/[^/?#]+/?$' -or $row.url -match '/0+/?$') { throw 'Each url must be a real group: https://www.facebook.com/groups/<id>/' }
            if ($row.visibility -cne 'PUBLIC') { throw 'Only PUBLIC sources are allowed' }
            if (([string]$row.basis).Trim().Length -lt 10 -or $row.basis -match '^Ejemplo') { throw 'Write in basis why each source may be read' }
            $dates = foreach ($field in 'approved_on', 'expires_on') {
                $date = [datetime]::MinValue
                if (-not [datetime]::TryParseExact([string]$row.$field, 'yyyy-MM-dd', [cultureinfo]::InvariantCulture, 'None', [ref]$date)) { throw 'The dates are YYYY-MM-DD' }
                $date
            }
            if ($dates[0] -gt $today -or $dates[1] -le $today) { throw 'The authorization of a source is not valid today' }
        }
        return ConvertTo-Json -InputObject $rows -Compress
    }
    if ($Value -notmatch '^gsk_[A-Za-z0-9]{20,}$') { throw 'It is not a Groq key' }
    return $Value
}

function Get-SecretPath([string]$Secret) { Join-Path $Folder ($Secret.Replace('/', '.') + '.dpapi') }

function Read-Saved([string]$Secret) {
    $path = Get-SecretPath $Secret
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    try { $secure = (Get-Content -LiteralPath $path -Raw).Trim() | ConvertTo-SecureString } catch { throw "$Secret cannot be decrypted by this Windows user" }
    try { return Format-Secret $Secret (ConvertTo-Plain $secure) } catch { throw "${Secret}: $($_.Exception.Message)" }
}

function Get-All {
    <# Every saved value that is valid. It stops if a needed one is missing. #>
    $values, $problems = [ordered]@{}, @()
    foreach ($secret in $names) {
        try {
            $value = Read-Saved $secret
            if ($value) { $values[$secret] = $value; Write-Host "OK       $secret" }
            elseif ($required -contains $secret) { $problems += "$secret is missing"; Write-Host "MISSING  $secret" }
            else { Write-Host "optional $secret is not saved" }
        } catch { $problems += $_.Exception.Message; Write-Host "WRONG    $($_.Exception.Message)" }
    }
    if ($values.Contains('deduplication/url') -and $values.Contains('deduplication/migration-url')) {
        $owners = foreach ($secret in 'deduplication/url', 'deduplication/migration-url') { $null = $values[$secret] -match $pattern; "$($Matches['user'])@$($Matches['database'])" }
        if ($owners[0] -cne $owners[1]) { $problems += 'the two database addresses are not of the same project and user'; Write-Host "WRONG    $($problems[-1])" }
    }
    if ($problems) { throw "Not ready: $($problems.Count) problems" }
    return $values
}

function Invoke-Aws([string[]]$Arguments) {
    $output = & aws @Arguments --region us-east-1 --output json
    if ($LASTEXITCODE -ne 0) { throw "AWS operation failed: $($Arguments[0]) $($Arguments[1])" }
    return ($output -join "`n")
}

if ($Action -eq 'Save') {
    if (-not $Name) { throw 'Use -Name' }
    if ($files -contains $Name) {
        if (-not $File) { throw "$Name needs -File" }
        $path = (Resolve-Path -LiteralPath $File).Path
        if ($path.StartsWith((Split-Path -Parent $PSScriptRoot), [StringComparison]::OrdinalIgnoreCase)) { throw 'Keep this file outside the repository' }
        $plain = [IO.File]::ReadAllText($path)
    } else {
        if ($File) { throw "$Name is typed, not read from a file" }
        $plain = ConvertTo-Plain (Read-Host "Value of $Name (hidden)" -AsSecureString)
    }
    try { $value = Format-Secret $Name $plain } catch { throw "${Name}: $($_.Exception.Message)" }
    New-Item -ItemType Directory -Force -Path $Folder | Out-Null
    $value | ConvertTo-SecureString -AsPlainText -Force | ConvertFrom-SecureString | Set-Content -LiteralPath (Get-SecretPath $Name) -Encoding Ascii
    Write-Host "Saved and encrypted: $Name"
    if ($File) { Write-Host 'The original file is still where it was. Delete it when you no longer need it.' }
}
elseif ($Action -eq 'Check') {
    $null = Get-All
    Write-Host 'Everything that is needed is ready'
}
else {
    if ($Account -notmatch '^\d{12}$' -or -not $AwsProfile) { throw 'Use -Account and -AwsProfile' }
    $values = Get-All
    $savedProfile = $env:AWS_PROFILE
    $keys = 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN'
    if ($keys | Where-Object { [Environment]::GetEnvironmentVariable($_) }) { throw 'Remove the AWS_* keys of this window: they win over the profile' }
    $env:AWS_PROFILE = $AwsProfile
    try {
        $actual = (Invoke-Aws 'sts', 'get-caller-identity' | ConvertFrom-Json).Account
        if ($actual -ne $Account) { throw "These credentials belong to account $actual, not to $Account" }
        $found = Invoke-Aws 'ssm', 'describe-parameters', '--parameter-filters', 'Key=Path,Option=Recursive,Values=/huellamap/qa' | ConvertFrom-Json
        $existing = @($found.Parameters | ForEach-Object { $_.Name })
        foreach ($secret in $values.Keys) {
            $parameter = "/huellamap/qa/$secret"
            if ($existing -contains $parameter -and -not $Replace) { Write-Host "kept     $secret already exists (-Replace changes it)"; continue }
            $bytes = [Text.Encoding]::UTF8.GetByteCount($values[$secret])
            if ($bytes -gt 8192) { throw "$secret has more than 8 KB" }
            # Only this user can read the folder. The value never is an argument, because other programs can see those.
            $temporary = Join-Path $env:LOCALAPPDATA ('huellamap-' + [guid]::NewGuid().ToString('N'))
            try {
                New-Item -ItemType Directory -Path $temporary | Out-Null
                $request = @{ Name = $parameter; Type = 'SecureString'; Value = $values[$secret]; Overwrite = [bool]$Replace
                    Tier = $(if ($bytes -gt 4096) { 'Advanced' } else { 'Standard' }) } | ConvertTo-Json -Compress
                $path = Join-Path $temporary 'parameter.json'
                [IO.File]::WriteAllText($path, $request, (New-Object Text.UTF8Encoding($false)))
                $null = Invoke-Aws 'ssm', 'put-parameter', '--cli-input-json', ('file://' + $path.Replace('\', '/'))
                Write-Host "stored   $secret"
            } finally { Remove-Item -LiteralPath $temporary -Recurse -Force -ErrorAction SilentlyContinue }
        }
    } finally { $env:AWS_PROFILE = $savedProfile }
}
