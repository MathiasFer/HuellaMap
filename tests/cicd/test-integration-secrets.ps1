# Tests of scripts/provision-integration-secrets.ps1 with invented values and a simulated AWS. DPAPI needs Windows.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'scripts\provision-integration-secrets.ps1'
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('huellamap-integration-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
$failures = 0
$secret = 'Invented-Value-77'
$tls = '?sslmode=verify-full&sslrootcert=/tmp/database-ca.pem'
$global:typed, $global:account, $global:existing = '', '190932707962', @()
$global:requests, $global:arguments = @(), @()

function Assert-True([bool]$Condition, [string]$Description) {
    if ($Condition) { Write-Host "PASS: $Description" } else { Write-Host "FAIL: $Description"; $script:failures++ }
}
function Read-Host { param([Parameter(Position = 0)]$Prompt, [switch]$AsSecureString) ConvertTo-SecureString $global:typed -AsPlainText -Force }
function aws {
    $global:arguments += ($args -join ' ')
    $global:LASTEXITCODE = 0
    if ($args[1] -eq 'get-caller-identity') { return "{`"Account`": `"$global:account`"}" }
    if ($args[1] -eq 'describe-parameters') { return (@{ Parameters = @($global:existing | ForEach-Object { @{ Name = $_ } }) } | ConvertTo-Json -Depth 4) }
    $global:requests += ([IO.File]::ReadAllText(($args[3] -replace '^file://')) | ConvertFrom-Json)
}
function Invoke-Tool([hashtable]$Options) {
    # Everything that the user would see, also the error.
    $script:failed = $false
    try { (& $script @Options -Folder "$tmp\store" 6>&1 | Out-String) } catch { $script:failed = $true; $_.Exception.Message }
}
function Save-Typed([string]$Name, [string]$Value) { $global:typed = $Value; Invoke-Tool @{ Action = 'Save'; Name = $Name } }
function Save-File([string]$Name, [string]$Value) { [IO.File]::WriteAllText("$tmp\input", $Value); Invoke-Tool @{ Action = 'Save'; Name = $Name; File = "$tmp\input" } }
function New-Cookie([string]$Name, [string]$Domain = '.facebook.com', [int]$Days = 30) {
    @{ name = $Name; value = $secret; domain = $Domain; path = '/'; storeId = 'unused'; expirationDate = [DateTimeOffset]::UtcNow.AddDays($Days).ToUnixTimeSeconds() }
}
function New-Source([hashtable]$Changes = @{}) {
    $source = @{ url = 'https://www.facebook.com/groups/123456/'; visibility = 'PUBLIC'; basis = 'The administrator authorized it in writing'
        approved_on = (Get-Date).AddDays(-1).ToString('yyyy-MM-dd'); expires_on = (Get-Date).AddDays(30).ToString('yyyy-MM-dd') }
    foreach ($key in $Changes.Keys) { $source[$key] = $Changes[$key] }
    ConvertTo-Json -InputObject @($source)
}

try {
    $text = ''
    $base = "postgresql://postgres.project:$secret@aws-0-us-east-1.pooler.supabase.com"
    foreach ($case in @(
            @('deduplication/url', "${base}:5432/postgres", 'port 6543'), @('deduplication/migration-url', "${base}:6543/postgres", 'port 5432'),
            @('deduplication/url', "postgresql://postgres:$secret@db.project.supabase.co:6543/postgres", 'Expected'),
            @('deduplication/url', "${base}:6543/postgres?sslmode=require", 'Remove the options'),
            @('deduplication/url', 'postgresql://postgres.project:[YOUR-PASSWORD]@aws-0-us-east-1.pooler.supabase.com:6543/postgres', 'placeholder'),
            @('enrichment/groq-api-key', $secret, 'Groq'))) {
        $output = Save-Typed $case[0] $case[1]; $text += $output
        Assert-True ($script:failed -and $output -match $case[2]) "$($case[0]) is refused: $($case[2])"
    }
    $session = { param($cookies) ConvertTo-Json -InputObject @($cookies) }
    foreach ($case in @(
            @('scraper/session', "{$secret", 'valid JSON'), @('scraper/session', (& $session (New-Cookie 'c_user')), 'no xs'),
            @('scraper/session', (& $session @((New-Cookie 'c_user'), (New-Cookie 'xs' '.facebook.com' -1))), 'expired'),
            @('scraper/session', (& $session @((New-Cookie 'c_user' 'notfacebook.com'), (New-Cookie 'xs' 'notfacebook.com'))), 'no c_user'),
            @('scraper/sources', (New-Source @{ visibility = 'PRIVATE' }), 'PUBLIC'), @('scraper/sources', (New-Source @{ expires_on = '2020-01-01' }), 'not valid today'),
            @('scraper/sources', (New-Source @{ url = 'https://www.facebook.com/groups/000000/' }), 'real group'), @('scraper/sources', (New-Source @{ extra = 'x' }), 'exactly'),
            @('deduplication/database-ca-pem', "-----BEGIN PRIVATE KEY-----`n$secret`n-----END PRIVATE KEY-----", 'private key'),
            @('deduplication/database-ca-pem', $secret, 'not a PEM'))) {
        $output = Save-File $case[0] $case[1]; $text += $output
        Assert-True ($script:failed -and $output -match $case[2]) "$($case[0]) is refused: $($case[2])"
    }
    Assert-True (-not (Test-Path "$tmp\store")) 'nothing invalid is saved'

    $key = [Security.Cryptography.RSA]::Create()
    $request = New-Object Security.Cryptography.X509Certificates.CertificateRequest('CN=test', $key, [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)
    $certificate = $request.CreateSelfSigned([DateTimeOffset]::Now.AddDays(-1), [DateTimeOffset]::Now.AddDays(9))
    $pem = "-----BEGIN CERTIFICATE-----`r`n" + [Convert]::ToBase64String($certificate.RawData, 'InsertLineBreaks') + "`r`n-----END CERTIFICATE-----`r`n"
    $text += Save-Typed 'deduplication/url' "${base}:6543/postgres"
    $text += Save-Typed 'deduplication/migration-url' "${base}:5432/postgres$tls"
    $text += Save-File 'deduplication/database-ca-pem' $pem
    $text += Save-File 'scraper/session' (& $session @((New-Cookie 'c_user'), (New-Cookie 'xs'), (New-Cookie 'other' '.example.com')))
    $output = Invoke-Tool @{ Action = 'Check' }; $text += $output
    Assert-True ($script:failed -and $global:arguments.Count -eq 0) 'a missing value is a failure, and nothing used AWS'
    $output = Invoke-Tool @{ Action = 'Publish'; Account = $global:account; AwsProfile = 'test' }; $text += $output
    Assert-True ($script:failed -and $global:arguments.Count -eq 0) 'nothing is published while one is missing'
    $output = Invoke-Tool @{ Action = 'Check'; Without = 'scraper' }; $text += $output
    Assert-True (-not $script:failed -and $output -notmatch 'scraper/') 'the values of the Scraper can wait'
    $global:account = '190932707962'
    $output = Invoke-Tool @{ Action = 'Publish'; Account = $global:account; AwsProfile = 'test'; Without = 'scraper' }; $text += $output
    Assert-True (-not $script:failed -and $global:requests.Count -eq 3 -and -not ($global:requests | Where-Object { $_.Name -match 'scraper' })) 'a saved session is not sent without the Scraper'
    $global:requests, $global:arguments = @(), @()
    $text += Save-File 'scraper/sources' (New-Source)
    $output = Invoke-Tool @{ Action = 'Check' }; $text += $output
    Assert-True (-not $script:failed) 'everything is ready without the optional key'
    $stored = (Get-ChildItem "$tmp\store" | ForEach-Object { Get-Content $_.FullName -Raw }) -join ''
    Assert-True ($stored -notmatch $secret -and $stored -match '^[0-9a-f\s]+$') 'the saved files are encrypted'

    $global:account = '612504579039'
    $output = Invoke-Tool @{ Action = 'Publish'; Account = '190932707962'; AwsProfile = 'test' }; $text += $output
    Assert-True ($script:failed -and $output -match 'not to 190932707962' -and $global:requests.Count -eq 0) 'another account is refused'
    $global:account, $global:existing = '190932707962', @('/huellamap/qa/deduplication/url')
    $output = Invoke-Tool @{ Action = 'Publish'; Account = '190932707962'; AwsProfile = 'test' }; $text += $output
    Assert-True ($global:requests.Count -eq 4 -and $output -match 'kept     deduplication/url') 'an existing value is kept'
    $global:existing = @()
    $global:requests = @()
    $text += Invoke-Tool @{ Action = 'Publish'; Account = '190932707962'; AwsProfile = 'test'; Replace = $true }
    $sent = @{}
    foreach ($row in $global:requests) { $sent[$row.Name] = $row }
    Assert-True ($sent.Count -eq 5 -and -not ($global:requests | Where-Object { $_.Type -ne 'SecureString' })) 'the five are SecureString'
    Assert-True ($sent['/huellamap/qa/deduplication/url'].Value -ceq "${base}:6543/postgres$tls" -and
        $sent['/huellamap/qa/deduplication/migration-url'].Value -ceq "${base}:5432/postgres$tls") 'both addresses check the certificate'
    $cookies = $sent['/huellamap/qa/scraper/session'].Value | ConvertFrom-Json
    Assert-True (@($cookies | ForEach-Object { $_ }).Count -eq 2 -and $sent['/huellamap/qa/scraper/session'].Value -notmatch 'storeId') 'only the needed cookies and fields'
    Assert-True ($sent['/huellamap/qa/scraper/sources'].Value.StartsWith('[{')) 'one source is still a list'
    Assert-True ($sent['/huellamap/qa/deduplication/database-ca-pem'].Value -notmatch "`r") 'the certificate has Linux line ends'
    Assert-True (-not (Get-ChildItem $env:LOCALAPPDATA | Where-Object { $_.Name -match '^huellamap-[0-9a-f]{32}$' })) 'no temporary file is left'
    $long = @((New-Cookie 'c_user'), (New-Cookie 'xs')) + @(1..45 | ForEach-Object { New-Cookie "cookie$_" })
    $text += Save-File 'scraper/session' (& $session $long)
    $global:requests = @()
    $text += Invoke-Tool @{ Action = 'Publish'; Account = '190932707962'; AwsProfile = 'test' }
    Assert-True (@($global:requests | Where-Object { $_.Tier -eq 'Advanced' }).Count -eq 1) 'only a long session uses the advanced type'
    Assert-True ($text -notmatch $secret -and ($global:arguments -join ' ') -notmatch $secret) 'no value is shown or passed as an argument'
}
finally { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
if ($failures) { Write-Host "$failures failed"; exit 1 }
Write-Host 'All passed'
