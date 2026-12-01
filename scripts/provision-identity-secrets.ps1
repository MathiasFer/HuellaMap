<#
.SYNOPSIS
    Creates the QA Keycloak runtime SecureString without changing existing database secrets.

.DESCRIPTION
    Verifies the huellamap-qa AWS account, reads the existing Keycloak database
    password without displaying it, prompts for a new bootstrap administrator
    password, and creates the identity-service application secret bundle only
    when that parameter does not already exist.

    -MigrateQaHostname updates the hostname and issuer in the existing QA
    application bundles, preserving all other settings and credentials.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("huellamap-qa")]
    [string]$AwsProfile,

    [switch]$MigrateQaHostname
)

$ErrorActionPreference = "Stop"
$region = "us-east-1"
$expectedAccount = "485209667102"
$qaOrigin = "https://qa.huellamap.dynv6.net"
$legacyQaOrigin = "https://matiasfernandezqa1.distribuidauce.org"
$parameterName = "/huellamap/qa/app/secrets/identity-service"
$databasePasswordName = "/huellamap/qa/data/postgres/keycloak-password"
$requestPath = Join-Path ([System.IO.Path]::GetTempPath()) ("huellamap-identity-" + [guid]::NewGuid().ToString("N") + ".json")
$databasePassword = $null
$adminPassword = $null
$adminPasswordConfirmation = $null

function Invoke-AwsText {
    param([Parameter(Mandatory = $true)][string[]]$Arguments)

    $previousPreference = $ErrorActionPreference

    try {
        $ErrorActionPreference = "Continue"
        $result = & aws @Arguments 2>&1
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
    }
    else {
        & chmod 600 $Path
        if ($LASTEXITCODE -ne 0) {
            throw "Could not restrict permissions on the temporary AWS request file."
        }
    }
}

try {
    $identityArgs = @(
        "sts", "get-caller-identity", "--profile", $AwsProfile,
        "--region", $region, "--query", "Account", "--output", "text"
    )
    $identity = Invoke-AwsText -Arguments $identityArgs
    if ($identity.ExitCode -ne 0 -or $identity.Output.Trim() -ne $expectedAccount) {
        throw "AWS account guard failed: profile '$AwsProfile' must resolve to account $expectedAccount."
    }

    if ($MigrateQaHostname) {
        $hostnameUpdates = @(
            @{ Name = $parameterName; Key = "KC_HOSTNAME"; Suffix = "/auth" }
            @{ Name = "/huellamap/qa/app/secrets/reports-service"; Key = "OIDC_ISSUER_URI"; Suffix = "/auth/realms/huellamap" }
        )
        $updates = foreach ($setting in $hostnameUpdates) {
            $result = Invoke-AwsText -Arguments @(
                "ssm", "get-parameter", "--name", $setting.Name, "--with-decryption",
                "--profile", $AwsProfile, "--region", $region, "--output", "json"
            )
            if ($result.ExitCode -ne 0) {
                throw "Could not read $($setting.Name). No parameters were changed."
            }

            $parameter = (ConvertFrom-Json -InputObject $result.Output).Parameter
            $value = $qaOrigin + $setting.Suffix
            $pattern = '(?m)^' + $setting.Key + '=[^\r\n]*'
            $allowed = @($legacyQaOrigin + $setting.Suffix; $value)
            $entries = [regex]::Matches($parameter.Value, $pattern)
            if ($parameter.Type -ne "SecureString" -or $entries.Count -ne 1 -or
                ($entries[0].Value.Substring($setting.Key.Length + 1) -cnotin $allowed)) {
                throw "Unexpected $($setting.Key) in $($setting.Name). No parameters were changed."
            }

            $updated = $parameter.Value -creplace $pattern, "$($setting.Key)=$value"
            if ($updated -cne $parameter.Value) {
                @{
                    Name = $setting.Name
                    Version = $parameter.Version
                    Value = $updated
                }
            }
        }

        if ($updates) {
            [System.IO.File]::WriteAllText($requestPath, "", (New-Object System.Text.UTF8Encoding($false)))
            Set-PrivateTempFilePermissions -Path $requestPath
        }
        foreach ($update in $updates) {
            $profileArgs = @("--profile", $AwsProfile, "--region", $region)
            $current = Invoke-AwsText -Arguments (@(
                "ssm", "get-parameter", "--name", $update.Name, "--query", "Parameter.Version", "--output", "text"
            ) + $profileArgs)
            if ($current.ExitCode -ne 0 -or $current.Output.Trim() -ne [string]$update.Version) {
                throw "$($update.Name) changed since it was read. Review its version, then rerun the migration."
            }

            $request = @{
                Name = $update.Name
                Type = "SecureString"
                Value = $update.Value
                Overwrite = $true
            }
            $json = ConvertTo-Json -InputObject $request -Compress
            [System.IO.File]::WriteAllText($requestPath, $json, (New-Object System.Text.UTF8Encoding($false)))
            $put = Invoke-AwsText -Arguments (@(
                "ssm", "put-parameter", "--cli-input-json", "file://$requestPath", "--query", "Version", "--output", "text"
            ) + $profileArgs)
            if ($put.ExitCode -ne 0) {
                throw "Could not update $($update.Name). Successful writes are reported above and the migration can be rerun."
            }
            Write-Host "Updated $($update.Name) from version $($update.Version) to $($put.Output.Trim())."
        }

        Write-Host "QA runtime hostnames are configured. Deploy QA to load the new values."
        return
    }


    $existingArgs = @(
        "ssm", "get-parameter", "--name", $parameterName,
        "--profile", $AwsProfile, "--region", $region,
        "--query", "Parameter.Name", "--output", "text"
    )
    $existing = Invoke-AwsText -Arguments $existingArgs
    if ($existing.ExitCode -eq 0) {
        throw "Parameter $parameterName already exists; refusing to overwrite it."
    }
    if ($existing.Output -notmatch "ParameterNotFound") {
        throw "Could not safely check whether $parameterName exists; no parameter was written."
    }

    $databaseArgs = @(
        "ssm", "get-parameter", "--name", $databasePasswordName, "--with-decryption",
        "--profile", $AwsProfile, "--region", $region,
        "--query", "Parameter.Value", "--output", "text"
    )
    $databaseResult = Invoke-AwsText -Arguments $databaseArgs
    if ($databaseResult.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($databaseResult.Output)) {
        throw "Could not read the existing Keycloak database SecureString; no parameter was written."
    }
    $databasePassword = $databaseResult.Output.TrimEnd("`r", "`n")

    $securePassword = Read-Host -Prompt "Enter a new Keycloak bootstrap administrator password (minimum 20 characters)" -AsSecureString
    $secureConfirmation = Read-Host -Prompt "Confirm the Keycloak bootstrap administrator password" -AsSecureString
    if ($securePassword.Length -lt 20) {
        throw "The administrator password must contain at least 20 characters."
    }

    $passwordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)
    try {
        $adminPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPointer)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPointer)
    }
    $confirmationPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureConfirmation)
    try {
        $adminPasswordConfirmation = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($confirmationPointer)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($confirmationPointer)
    }
    if ($adminPassword -ne $adminPasswordConfirmation) {
        throw "Administrator password confirmation failed."
    }
    if ($adminPassword -notmatch "^[A-Za-z0-9!#%^&*()+,.:@_-]{20,128}$") {
        throw "Use 20 to 128 ASCII letters, digits or env-file-safe punctuation (!#%^&*()+,.:@_-)."
    }

    $value = @(
        "KC_BOOTSTRAP_ADMIN_USERNAME=huellamap-admin"
        "KC_BOOTSTRAP_ADMIN_PASSWORD=$adminPassword"
        "KC_DB=postgres"
        "KC_DB_URL=jdbc:postgresql://10.10.10.10:5432/keycloak"
        "KC_DB_USERNAME=keycloak"
        "KC_DB_PASSWORD=$databasePassword"
        "KC_HOSTNAME=$qaOrigin/auth"
        "KC_HOSTNAME_STRICT=true"
        "JAVA_OPTS_APPEND=-Xms256m -Xmx512m"
    ) -join "`n"

    [System.IO.File]::WriteAllText($requestPath, "", (New-Object System.Text.UTF8Encoding($false)))
    Set-PrivateTempFilePermissions -Path $requestPath
    $request = [ordered]@{
        Name        = $parameterName
        Description = "HuellaMap QA Keycloak runtime configuration and bootstrap credentials"
        Type        = "SecureString"
        Value       = $value
    }
    $json = ConvertTo-Json -InputObject $request -Depth 4 -Compress
    [System.IO.File]::WriteAllText($requestPath, $json, (New-Object System.Text.UTF8Encoding($false)))

    $putArgs = @(
        "ssm", "put-parameter", "--cli-input-json", "file://$requestPath",
        "--profile", $AwsProfile, "--region", $region,
        "--query", "Version", "--output", "text"
    )
    $put = Invoke-AwsText -Arguments $putArgs
    if ($put.ExitCode -ne 0) {
        throw "Could not create $parameterName. Existing database credentials were not changed."
    }

    Write-Host "Created $parameterName as SecureString (version $($put.Output.Trim()))."
    Write-Host "The existing database password was reused; no secret values were displayed."
}
finally {
    if (Test-Path -LiteralPath $requestPath) {
        Remove-Item -LiteralPath $requestPath -Force -ErrorAction SilentlyContinue
    }
    $databasePassword = $null
    $adminPassword = $null
    $adminPasswordConfirmation = $null
}
