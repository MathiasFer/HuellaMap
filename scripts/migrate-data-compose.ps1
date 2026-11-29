<#
.SYNOPSIS
    Runs or rolls back the HM-21 Compose filename/systemd migration through SSM.

.DESCRIPTION
    This script is intentionally separate from Terraform deployment. It validates
    the AWS account, target instance tag, and SSM status before invoking the remote
    migration script. Running it changes configuration on the selected instance.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("qa", "prod")]
    [string]$Environment,

    [Parameter(Mandatory = $true)]
    [string]$AwsProfile,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^i-[0-9a-f]{8,17}$")]
    [string]$InstanceId,

    [Parameter(Mandatory = $false)]
    [switch]$Rollback,

    [Parameter(Mandatory = $false)]
    [ValidatePattern("^(qa|prod)-[a-f0-9]{16}$")]
    [string]$BackupId,

    [Parameter(Mandatory = $false)]
    [ValidateRange(30, 1800)]
    [int]$SsmWaitTimeoutSeconds = 600
)

$ErrorActionPreference = "Stop"
$region = "us-east-1"
$expectedAccount = if ($Environment -eq "qa") { "485209667102" } else { "911352156609" }
$scriptPath = Join-Path $PSScriptRoot "migrate-data-compose.sh"
$actualAccount = (& aws sts get-caller-identity --profile $AwsProfile --region $region --query Account --output text).Trim()
if ($LASTEXITCODE -ne 0 -or $actualAccount -ne $expectedAccount) {
    throw "AWS account guard failed: expected $expectedAccount for $Environment, got '$actualAccount'."
}
if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
    throw "Migration script not found: $scriptPath"
}
if ($Rollback -and -not $BackupId) {
    throw "-BackupId is required with -Rollback."
}
if (-not $Rollback -and $BackupId) {
    throw "-BackupId is only valid with -Rollback."
}
if ($BackupId -and -not $BackupId.StartsWith("$Environment-")) {
    throw "Backup ID does not match the selected environment."
}

$instanceArgs = @(
    "ec2", "describe-instances", "--profile", $AwsProfile, "--region", $region,
    "--instance-ids", $InstanceId, "--output", "json"
)
$instanceResponse = (& aws @instanceArgs | ConvertFrom-Json)
if ($LASTEXITCODE -ne 0 -or -not $instanceResponse.Reservations[0].Instances[0]) {
    throw "Could not resolve instance $InstanceId in the selected account."
}
$instance = $instanceResponse.Reservations[0].Instances[0]
$nameTag = ($instance.Tags | Where-Object { $_.Key -eq "Name" } | Select-Object -First 1).Value
if ($instance.State.Name -ne "running" -or $nameTag -ne "huellamap-$Environment-data") {
    throw "Target must be the running huellamap-$Environment-data instance."
}

$awsArgs = @("--profile", $AwsProfile, "--region", $region)
$deadline = (Get-Date).AddSeconds($SsmWaitTimeoutSeconds)
do {
    $pingArgs = $awsArgs + @(
        "ssm", "describe-instance-information",
        "--filters", "Key=InstanceIds,Values=$InstanceId",
        "--query", "InstanceInformationList[0].PingStatus", "--output", "text"
    )
    $pingStatus = (& aws @pingArgs 2>$null).Trim()
    if ($LASTEXITCODE -eq 0 -and $pingStatus -eq "Online") { break }
    Start-Sleep -Seconds 5
} while ((Get-Date) -lt $deadline)
if ($pingStatus -ne "Online") {
    throw "Instance $InstanceId did not become SSM Online within ${SsmWaitTimeoutSeconds}s."
}

$action = if ($Rollback) { "rollback" } else { "apply" }
$backupArgument = if ($BackupId) { $BackupId } else { "" }
$remoteScript = [System.IO.File]::ReadAllText($scriptPath)
$inputBytes = [System.Text.Encoding]::UTF8.GetBytes($remoteScript)
$compressedStream = New-Object System.IO.MemoryStream
$gzipStream = [System.IO.Compression.GzipStream]::new(
    $compressedStream,
    [System.IO.Compression.CompressionMode]::Compress,
    $true
)
$gzipStream.Write($inputBytes, 0, $inputBytes.Length)
$gzipStream.Dispose()
$scriptBase64 = [Convert]::ToBase64String($compressedStream.ToArray())
$compressedStream.Dispose()
$command = "printf '%s' '$scriptBase64' | base64 -d | gzip -dc | bash -s -- $Environment $action $backupArgument"

$request = [ordered]@{
    DocumentName   = "AWS-RunShellScript"
    InstanceIds    = @($InstanceId)
    Parameters     = @{ commands = @($command) }
    Comment        = "HuellaMap HM-21 Docker Compose $action"
    TimeoutSeconds = 600
}
$requestPath = Join-Path $env:TEMP ("huellamap-migrate-" + [guid]::NewGuid().ToString("N") + ".json")
$json = ConvertTo-Json -InputObject $request -Depth 10 -Compress
[System.IO.File]::WriteAllText($requestPath, $json, (New-Object System.Text.UTF8Encoding($false)))

try {
    $sendArgs = $awsArgs + @(
        "ssm", "send-command", "--cli-input-json", "file://$requestPath",
        "--query", "Command.CommandId", "--output", "text"
    )
    $commandId = (& aws @sendArgs).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $commandId) {
        throw "Failed to send migration command to $InstanceId."
    }
    Write-Host "SSM command $commandId sent to $InstanceId. Action: $action"

    $deadline = (Get-Date).AddSeconds($SsmWaitTimeoutSeconds)
    $status = "Pending"
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        $statusArgs = $awsArgs + @(
            "ssm", "get-command-invocation", "--command-id", $commandId,
            "--instance-id", $InstanceId, "--query", "Status", "--output", "text"
        )
        $status = (& aws @statusArgs 2>$null).Trim()
        if ($LASTEXITCODE -eq 0 -and $status -in @("Success", "Failed", "TimedOut", "Cancelled")) { break }
    }
    if ($status -notin @("Success", "Failed", "TimedOut", "Cancelled")) {
        throw "SSM migration command $commandId did not complete within ${SsmWaitTimeoutSeconds}s."
    }

    $outputArgs = $awsArgs + @(
        "ssm", "get-command-invocation", "--command-id", $commandId,
        "--instance-id", $InstanceId, "--query", "StandardOutputContent", "--output", "text"
    )
    $output = & aws @outputArgs
    $errorArgs = $awsArgs + @(
        "ssm", "get-command-invocation", "--command-id", $commandId,
        "--instance-id", $InstanceId, "--query", "StandardErrorContent", "--output", "text"
    )
    $errorOutput = & aws @errorArgs
    if ($output -and $output -ne "None") { Write-Host $output }
    if ($errorOutput -and $errorOutput -ne "None") { Write-Host $errorOutput }
    if ($status -ne "Success") {
        throw "SSM migration command $commandId failed with status $status."
    }
}
finally {
    Remove-Item -LiteralPath $requestPath -Force -ErrorAction SilentlyContinue
}
