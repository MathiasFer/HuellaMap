<#
.SYNOPSIS
    Idempotently configures only the HuellaMap public browser OIDC client.

.DESCRIPTION
    Adds the Reports Service audience scope when missing and configures
    huellamap-web for the exact development and QA callbacks. Existing native
    clients, users, and credentials are not modified.
#>
[CmdletBinding()]
param(
    [string]$BaseUrl = "http://localhost:8180/auth",

    [System.Management.Automation.PSCredential]$Credential
)

$ErrorActionPreference = "Stop"
$realm = "huellamap"
$clientId = "huellamap-web"
$developmentOrigin = "http://localhost:5173"
$qaOrigin = "https://matiasfernandezqa1.distribuidauce.org"
$audienceScopeName = "reports-service-audience"
$base = $BaseUrl.TrimEnd("/")

if ($base -notmatch "^https://[^/]+(?:/auth)?$" -and
    $base -notmatch "^http://(localhost|127\.0\.0\.1)(:\d+)?(?:/auth)?$") {
    throw "Keycloak must be reached through HTTPS or a loopback development/tunnel URL."
}

if (-not $Credential) {
    $Credential = Get-Credential -Message "Keycloak master-realm administrator credentials"
}
if (-not $Credential -or [string]::IsNullOrWhiteSpace($Credential.UserName)) {
    throw "Keycloak administrator credentials are required."
}

$passwordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Credential.Password)
$password = $null
$accessToken = $null
try {
    $password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPointer)
    if ([string]::IsNullOrWhiteSpace($password)) {
        throw "Keycloak administrator password is required."
    }

    $token = Invoke-RestMethod -Method Post `
        -Uri "$base/realms/master/protocol/openid-connect/token" `
        -ContentType "application/x-www-form-urlencoded" `
        -Body @{
            grant_type = "password"
            client_id  = "admin-cli"
            username   = $Credential.UserName
            password   = $password
        }
    if ([string]::IsNullOrWhiteSpace($token.access_token)) {
        throw "Keycloak did not return an administrator access token."
    }
    $accessToken = $token.access_token
    $headers = @{ Authorization = "Bearer $accessToken" }

    $scopeUrl = "$base/admin/realms/$realm/client-scopes"
    $scopes = @(Invoke-RestMethod -Method Get -Uri $scopeUrl -Headers $headers)
    $scope = @($scopes | Where-Object { $_.name -eq $audienceScopeName })
    if ($scope.Count -gt 1) {
        throw "The realm contains duplicate $audienceScopeName client scopes."
    }
    if ($scope.Count -eq 0) {
        $scopeDefinition = @{
            name        = $audienceScopeName
            description = "Adds the reports-service audience to HuellaMap access tokens."
            protocol    = "openid-connect"
            attributes  = @{
                "include.in.token.scope" = "true"
                "display.on.consent.screen" = "false"
            }
            protocolMappers = @(@{
                name           = "reports-service audience"
                protocol       = "openid-connect"
                protocolMapper = "oidc-audience-mapper"
                consentRequired = $false
                config         = @{
                    "included.custom.audience" = "reports-service"
                    "id.token.claim"            = "false"
                    "access.token.claim"        = "true"
                }
            })
        }
        Invoke-RestMethod -Method Post -Uri $scopeUrl -Headers $headers `
            -ContentType "application/json" -Body (ConvertTo-Json $scopeDefinition -Depth 10) | Out-Null
        $scopes = @(Invoke-RestMethod -Method Get -Uri $scopeUrl -Headers $headers)
        $scope = @($scopes | Where-Object { $_.name -eq $audienceScopeName })
    }

    $mappers = @($scope[0].protocolMappers)
    $audienceMapper = @($mappers | Where-Object { $_.name -eq "reports-service audience" })
    if ($audienceMapper.Count -ne 1 -or
        $audienceMapper[0].protocolMapper -ne "oidc-audience-mapper" -or
        $audienceMapper[0].config["included.custom.audience"] -ne "reports-service" -or
        $audienceMapper[0].config["access.token.claim"] -ne "true" -or
        $audienceMapper[0].config["id.token.claim"] -ne "false") {
        throw "The existing Reports Service audience scope does not match the required access-token configuration."
    }

    $clientsUrl = "$base/admin/realms/$realm/clients?clientId=$clientId"
    $clients = @(Invoke-RestMethod -Method Get -Uri $clientsUrl -Headers $headers)
    $existingClient = @($clients | Where-Object { $_.clientId -eq $clientId })
    if ($existingClient.Count -gt 1) {
        throw "The realm contains duplicate $clientId clients."
    }

    $client = $null
    if ($existingClient.Count -eq 1) {
        $client = $existingClient[0]
        if ($client.PSObject.Properties["secret"]) {
            [void]$client.PSObject.Properties.Remove("secret")
        }
    } else {
        $client = @{ clientId = $clientId }
    }

    $attributes = @{}
    if ($client.attributes) {
        foreach ($property in $client.attributes.PSObject.Properties) {
            $attributes[$property.Name] = $property.Value
        }
    }
    $attributes["pkce.code.challenge.method"] = "S256"
    $attributes["post.logout.redirect.uris"] = "$developmentOrigin/##$qaOrigin/"

    $client.enabled = $true
    $client.name = "HuellaMap Web"
    $client.protocol = "openid-connect"
    $client.publicClient = $true
    $client.standardFlowEnabled = $true
    $client.implicitFlowEnabled = $false
    $client.directAccessGrantsEnabled = $false
    $client.serviceAccountsEnabled = $false
    $client.authorizationServicesEnabled = $false
    $client.redirectUris = @("$developmentOrigin/oidc/callback", "$qaOrigin/oidc/callback")
    $client.webOrigins = @($developmentOrigin, $qaOrigin)
    $client.attributes = $attributes

    $clientJson = ConvertTo-Json -InputObject $client -Depth 20
    if ($existingClient.Count -eq 1) {
        $clientUrl = "$base/admin/realms/$realm/clients/$($client.id)"
        Invoke-RestMethod -Method Put -Uri $clientUrl -Headers $headers `
            -ContentType "application/json" -Body $clientJson | Out-Null
    } else {
        Invoke-RestMethod -Method Post -Uri "$base/admin/realms/$realm/clients" -Headers $headers `
            -ContentType "application/json" -Body $clientJson | Out-Null
        $clients = @(Invoke-RestMethod -Method Get -Uri $clientsUrl -Headers $headers)
        $existingClient = @($clients | Where-Object { $_.clientId -eq $clientId })
        if ($existingClient.Count -ne 1) {
            throw "Keycloak did not create exactly one $clientId client."
        }
        $client = $existingClient[0]
    }

    $defaultScopesUrl = "$base/admin/realms/$realm/clients/$($client.id)/default-client-scopes"
    $defaultScopes = @(Invoke-RestMethod -Method Get -Uri $defaultScopesUrl -Headers $headers)
    if (-not ($defaultScopes | Where-Object { $_.name -eq $audienceScopeName })) {
        Invoke-RestMethod -Method Put `
            -Uri "$defaultScopesUrl/$($scope[0].id)" `
            -Headers $headers | Out-Null
    }

    Write-Host "Configured $clientId with exact development/QA redirects, PKCE S256, no direct grants, and the Reports Service audience scope."
}
finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPointer)
    $password = $null
    $accessToken = $null
}
