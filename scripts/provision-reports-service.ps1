<#
.SYNOPSIS
    Prepares private Reports image storage and the service SecureString bundle.

.DESCRIPTION
    Reuses the existing PostgreSQL Reports password, never prints secret values,
    and preserves it when refreshing the application bundle. n8n is disabled
    and its endpoint/credentials are not provisioned by this script.

.EXAMPLE
    .\scripts\provision-reports-service.ps1 -Environment qa -AwsProfile huellamap-qa `
        -DataHost 10.10.10.10 `
        -IssuerUri https://matiasfernandezqa1.distribuidauce.org/auth/realms/huellamap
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

    [Parameter(Mandatory = $false)]
    [string]$AwsProfile,

    [Parameter(Mandatory = $false)]
    [ValidatePattern("^[A-Za-z0-9._/-]+$")]
    [string]$GroqModel = "qwen/qwen3.8-27b"
)

$ErrorActionPreference = "Stop"
$region = "us-east-1"
$expectedAccount = if ($Environment -eq "qa") { "485209667102" } else { "911352156609" }
$profileArgs = @()
if ($AwsProfile) { $profileArgs = @("--profile", $AwsProfile) }
$prefix = "/huellamap/$Environment"
$reportsParameter = "$prefix/app/secrets/reports-service"
$reportsPasswordParameter = "$prefix/data/postgres/reports-password"
$bucket = "huellamap-reports-$Environment-$expectedAccount"
$temporaryFiles = [System.Collections.Generic.List[string]]::new()
$reportsPassword = $null
$groqKey = $null

function Invoke-Aws {
    param([Parameter(Mandatory = $true)][string[]]$Arguments)

    $previousPreference = $ErrorActionPreference

    try {
        $ErrorActionPreference = "Continue"
        $result = & aws @Arguments @profileArgs --region $region --no-cli-pager 2>&1
        $exitCode = $LASTEXITCODE

        return @{
            ExitCode = $exitCode
            Output   = ($result -join [Environment]::NewLine)
        }
    }
    finally {
        $ErrorActionPreference = $previousPreference
    }
}
function Set-PrivateTempFilePermissions {
    param([Parameter(Mandatory = $true)][string]$Path)

    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $acl = Get-Acl -LiteralPath $Path
        $acl.SetAccessRuleProtection($true, $false)
        foreach ($rule in @($acl.Access)) {
            [void]$acl.RemoveAccessRuleAll($rule)
        }
        $access = New-Object Security.AccessControl.FileSystemAccessRule(
            $identity.Name,
            [Security.AccessControl.FileSystemRights]::FullControl,
            [Security.AccessControl.AccessControlType]::Allow
        )
        [void]$acl.AddAccessRule($access)
        Set-Acl -LiteralPath $Path -AclObject $acl
    } else {
        & chmod 600 $Path
        if ($LASTEXITCODE -ne 0) {
            throw "Could not restrict permissions on a temporary AWS request file."
        }
    }
}

function Write-PrivateJsonFile {
    param([Parameter(Mandatory = $true)][object]$Value)

    $path = Join-Path ([System.IO.Path]::GetTempPath()) (
        "huellamap-reports-" + [Guid]::NewGuid().ToString("N") + ".json"
    )
    $json = ConvertTo-Json -InputObject $Value -Depth 20 -Compress
    [System.IO.File]::WriteAllText($path, $json, (New-Object System.Text.UTF8Encoding($false)))
    $temporaryFiles.Add($path)
    Set-PrivateTempFilePermissions -Path $path
    return $path
}

function ConvertFrom-EnvironmentBundle {
    param([string]$Text)

    $values = @{}
    foreach ($line in ($Text -split "`r?`n")) {
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        if ($line -notmatch "^(?<name>[A-Z_][A-Z0-9_]*)=(?<value>.*)$") {
            throw "The existing Reports Service bundle contains a malformed entry; refusing to overwrite it."
        }
        $name = $Matches.name
        if ($values.ContainsKey($name)) {
            throw "The existing Reports Service bundle contains a duplicate key; refusing to overwrite it."
        }
        $values[$name] = $Matches.value
    }
    return $values
}

function Test-GroqModelAvailability {
    param(
        [Parameter(Mandatory = $true)][string]$ApiKey,
        [Parameter(Mandatory = $true)][string]$Model
    )

    try {
        $catalog = Invoke-RestMethod -Method Get `
            -Uri "https://api.groq.com/openai/v1/models" `
            -Headers @{ Authorization = "Bearer $ApiKey" } `
            -TimeoutSec 20
    } catch {
        throw "Groq model availability could not be verified with the supplied key; no Reports Service secret was written."
    }
    if (-not (@($catalog.data | Where-Object { $_.id -eq $Model }).Count -gt 0)) {
        throw "The selected Groq model is not available to the supplied account; no Reports Service secret was written."
    }
}

function Ensure-PrivateBucket {
    $head = Invoke-Aws -Arguments @("s3api", "head-bucket", "--bucket", $bucket)
    if ($head.ExitCode -ne 0) {
        if ($head.Output -notmatch "(?i)404|Not Found|NoSuchBucket") {
            throw "Could not verify access to the Reports bucket; refusing to create or change it."
        }
        $create = Invoke-Aws -Arguments @("s3api", "create-bucket", "--bucket", $bucket)
        if ($create.ExitCode -ne 0) {
            throw "Could not create the environment's Reports image bucket."
        }
    }

    $publicAccess = Invoke-Aws -Arguments @(
        "s3api", "put-public-access-block", "--bucket", $bucket,
        "--public-access-block-configuration",
        "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
    )
    if ($publicAccess.ExitCode -ne 0) { throw "Could not block public access to the Reports image bucket." }

    $ownership = Invoke-Aws -Arguments @(
        "s3api", "put-bucket-ownership-controls", "--bucket", $bucket,
        "--ownership-controls", "Rules=[{ObjectOwnership=BucketOwnerEnforced}]"
    )
    if ($ownership.ExitCode -ne 0) { throw "Could not enforce Reports bucket ownership controls." }

    $encryption = Invoke-Aws -Arguments @(
        "s3api", "put-bucket-encryption", "--bucket", $bucket,
        "--server-side-encryption-configuration",
        "Rules=[{ApplyServerSideEncryptionByDefault={SSEAlgorithm=AES256}}]"
    )
    if ($encryption.ExitCode -ne 0) { throw "Could not enable default encryption for the Reports bucket." }

    $policyResult = Invoke-Aws -Arguments @(
        "s3api", "get-bucket-policy", "--bucket", $bucket, "--query", "Policy", "--output", "text"
    )
    if ($policyResult.ExitCode -eq 0) {
        try {
            $policy = $policyResult.Output | ConvertFrom-Json
        } catch {
            throw "The existing Reports bucket policy is invalid JSON; refusing to replace it."
        }
    } elseif ($policyResult.Output -match "NoSuchBucketPolicy") {
        $policy = @{ Version = "2012-10-17"; Statement = @() }
    } else {
        throw "Could not safely read the Reports bucket policy."
    }

    $statements = @($policy.Statement)
    $transportDeny = @($statements | Where-Object { $_.Sid -eq "DenyInsecureTransport" })
    if ($transportDeny.Count -gt 1) {
        throw "The Reports bucket has duplicate transport-deny statements."
    }
    if ($transportDeny.Count -eq 0) {
        $statements += @{
            Sid       = "DenyInsecureTransport"
            Effect    = "Deny"
            Principal = "*"
            Action    = "s3:*"
            Resource  = @("arn:aws:s3:::$bucket", "arn:aws:s3:::$bucket/*")
            Condition = @{ Bool = @{ "aws:SecureTransport" = "false" } }
        }
        $policy.Statement = $statements
        $policyFile = Write-PrivateJsonFile -Value $policy
        $putPolicy = Invoke-Aws -Arguments @(
            "s3api", "put-bucket-policy", "--bucket", $bucket, "--policy", "file://$policyFile"
        )
        if ($putPolicy.ExitCode -ne 0) { throw "Could not enforce TLS for the Reports bucket." }
    } elseif ($transportDeny[0].Effect -ne "Deny" -or
        $transportDeny[0].Condition.Bool."aws:SecureTransport" -ne "false") {
        throw "The existing Reports bucket transport policy is not the required deny-insecure-transport rule."
    }
}

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
    throw "AWS CLI was not found in PATH."
}

try {
    $identity = Invoke-Aws -Arguments @(
        "sts", "get-caller-identity", "--query", "Account", "--output", "text"
    )
    if ($identity.ExitCode -ne 0 -or $identity.Output.Trim() -ne $expectedAccount) {
        throw "AWS account guard failed for $Environment; expected account $expectedAccount."
    }

    $databaseResult = Invoke-Aws -Arguments @(
        "ssm", "get-parameter", "--name", $reportsPasswordParameter, "--with-decryption",
        "--query", "Parameter.Value", "--output", "text"
    )
    if ($databaseResult.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($databaseResult.Output)) {
        throw "The existing Reports database SecureString could not be read; it was not changed."
    }
    $reportsPassword = $databaseResult.Output.TrimEnd("`r", "`n")

    $bundleResult = Invoke-Aws -Arguments @(
        "ssm", "get-parameter", "--name", $reportsParameter, "--with-decryption",
        "--query", "Parameter.Value", "--output", "text"
    )
    $existingBundle = @{}
    $parameterExists = $bundleResult.ExitCode -eq 0
    if ($parameterExists) {
        $existingBundle = ConvertFrom-EnvironmentBundle -Text $bundleResult.Output
        if ($existingBundle.ContainsKey("REPORTS_DB_PASSWORD") -and
            $existingBundle["REPORTS_DB_PASSWORD"] -cne $reportsPassword) {
            throw "The Reports bundle database password differs from the existing database SecureString; refusing to overwrite credentials."
        }
    } elseif ($bundleResult.Output -notmatch "ParameterNotFound") {
        throw "Could not safely inspect the existing Reports Service SecureString."
    }

    if (-not [string]::IsNullOrWhiteSpace($env:GROQ_API_KEY)) {
        $groqKey = $env:GROQ_API_KEY
    } elseif ($existingBundle.ContainsKey("GROQ_API_KEY") -and
        -not [string]::IsNullOrWhiteSpace($existingBundle["GROQ_API_KEY"])) {
        $groqKey = $existingBundle["GROQ_API_KEY"]
    } else {
        $secureInput = Read-Host "Groq API key (leave empty to keep image analysis disabled)" -AsSecureString
        $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureInput)
        try {
            $groqKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
        } finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
        }
    }
    if (-not [string]::IsNullOrWhiteSpace($groqKey)) {
        Test-GroqModelAvailability -ApiKey $groqKey -Model $GroqModel
    }

    Ensure-PrivateBucket

    foreach ($key in @($existingBundle.Keys)) {
        if ($key -like "N8N_*") { [void]$existingBundle.Remove($key) }
    }
    $issuerJwksUri = "http://identity-service:8080/auth/realms/huellamap/protocol/openid-connect/certs"
    $existingBundle["REPORTS_DB_URL"] = "jdbc:postgresql://${DataHost}:5432/reports"
    $existingBundle["REPORTS_DB_USER"] = "reports"
    $existingBundle["REPORTS_DB_PASSWORD"] = $reportsPassword
    $existingBundle["KAFKA_BOOTSTRAP_SERVERS"] = "${DataHost}:9092"
    $existingBundle["REPORTS_KAFKA_TOPIC"] = "reports.events"
    $existingBundle["REPORTS_KAFKA_RETENTION_MS"] = "604800000"
    $existingBundle["REPORTS_KAFKA_RETENTION_BYTES"] = "1073741824"
    $existingBundle["REPORTS_S3_BUCKET"] = $bucket
    $existingBundle["AWS_REGION"] = $region
    $existingBundle["OIDC_ISSUER_URI"] = $IssuerUri
    $existingBundle["OIDC_JWKS_URI"] = $issuerJwksUri
    $existingBundle["OIDC_AUDIENCE"] = "reports-service"
    $existingBundle["N8N_ENABLED"] = "false"
    $groqEnabled = if ([string]::IsNullOrWhiteSpace($groqKey)) { "false" } else { "true" }
    $existingBundle["GROQ_ENABLED"] = $groqEnabled
    $existingBundle["GROQ_API_KEY"] = if ($groqKey) { $groqKey } else { "" }
    $existingBundle["GROQ_MODEL"] = $GroqModel
    $existingBundle["GROQ_MAX_REQUESTS_PER_HOUR"] = "10"

    $bundleLines = @(
        foreach ($key in ($existingBundle.Keys | Sort-Object)) {
            "$key=$($existingBundle[$key])"
        }
    )
    $bundleValue = $bundleLines -join "`n"
    $parameter = @{
        Name        = $reportsParameter
        Description = "Reports Service runtime configuration"
        Type        = "SecureString"
        Value       = $bundleValue
        Overwrite   = $parameterExists
        Tags        = @(
            @{ Key = "Project"; Value = "huellamap" },
            @{ Key = "Environment"; Value = $Environment },
            @{ Key = "Tier"; Value = "app" },
            @{ Key = "Ticket"; Value = "HM-24" }
        )
    }
    $parameterFile = Write-PrivateJsonFile -Value $parameter
    $write = Invoke-Aws -Arguments @(
        "ssm", "put-parameter", "--cli-input-json", "file://$parameterFile"
    )
    if ($write.ExitCode -ne 0) {
        throw "Could not create or refresh the Reports Service SecureString bundle."
    }

    Write-Host "Reports SecureString prepared at $reportsParameter."
    Write-Host "Private S3 bucket prepared with public access blocked, encryption, and TLS enforcement: $bucket."
    Write-Host "The existing PostgreSQL Reports password was reused unchanged. n8n remains disabled."
    if ($groqKey) {
        Write-Host "Groq model availability was verified for the supplied account; the key value was not displayed."
    } else {
        Write-Host "Groq image analysis remains disabled; no API key was configured."
    }
    Write-Host "The application instance role still requires bucket-scoped S3 object permissions."
}
finally {
    foreach ($file in $temporaryFiles) {
        if (Test-Path -LiteralPath $file) {
            Remove-Item -LiteralPath $file -Force
        }
    }
    $reportsPassword = $null
    $groqKey = $null
    $bundleValue = $null
}
