<#
.SYNOPSIS
    Verifies HM-21 data services and application-to-data connectivity through SSM.

.DESCRIPTION
    Waits for SSM, the persistent EBS mount, systemd, and healthy containers with
    bounded timeouts. Checks PostgreSQL/PostGIS, Kafka, authenticated Elasticsearch,
    and private connectivity from each running application instance.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("qa", "prod")]
    [string]$Environment,

    [Parameter(Mandatory = $false)]
    [string]$AwsProfile,

    [Parameter(Mandatory = $false)]
    [string]$InstanceId,

    [Parameter(Mandatory = $false)]
    [ValidateRange(30, 3600)]
    [int]$SsmWaitTimeoutSeconds = 1200,

    [Parameter(Mandatory = $false)]
    [ValidateRange(30, 900)]
    [int]$StorageWaitTimeoutSeconds = 180,

    [Parameter(Mandatory = $false)]
    [ValidateRange(60, 1200)]
    [int]$ServiceWaitTimeoutSeconds = 600,

    [Parameter(Mandatory = $false)]
    [ValidateRange(1, 60)]
    [int]$PollIntervalSeconds = 5
)

$ErrorActionPreference = "Stop"
$region = "us-east-1"
$expectedAccount = if ($Environment -eq "qa") { "485209667102" } else { "911352156609" }
$scriptPath = Join-Path $PSScriptRoot "verify-data-services-remote.sh"
if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
    throw "Remote verifier not found: $scriptPath"
}

$awsArgs = @()
if ($AwsProfile) { $awsArgs += @("--profile", $AwsProfile) }

$actualAccount = (& aws sts get-caller-identity @awsArgs --region $region --query Account --output text).Trim()
if ($LASTEXITCODE -ne 0 -or $actualAccount -ne $expectedAccount) {
    throw "AWS account guard failed: expected $expectedAccount for $Environment, got '$actualAccount'."
}

function Wait-SsmManagedInstance {
    param([Parameter(Mandatory = $true)][string]$TargetInstanceId)

    $deadline = (Get-Date).AddSeconds($SsmWaitTimeoutSeconds)
    $startedAt = Get-Date
    $nextProgress = $startedAt.AddSeconds(10)
    $pingStatus = "Unknown"
    while ((Get-Date) -lt $deadline) {
        $statusArgs = $awsArgs + @(
            "ssm", "describe-instance-information", "--region", $region,
            "--filters", "Key=InstanceIds,Values=$TargetInstanceId",
            "--query", "InstanceInformationList[0].PingStatus", "--output", "text"
        )
        $statusOutput = & aws @statusArgs 2>$null
        if ($LASTEXITCODE -eq 0 -and $statusOutput) {
            $pingStatus = $statusOutput.Trim()
        }
        if ($LASTEXITCODE -eq 0 -and $pingStatus -eq "Online") { return }
        if ((Get-Date) -ge $nextProgress) {
            $elapsed = [int]((Get-Date) - $startedAt).TotalSeconds
            Write-Host "[ssm] waiting for ${TargetInstanceId}: ping=$pingStatus elapsed=${elapsed}s"
            $nextProgress = (Get-Date).AddSeconds(10)
        }
        $sleepSeconds = [Math]::Min(
            $PollIntervalSeconds,
            [Math]::Max(1, [int][Math]::Ceiling(($nextProgress - (Get-Date)).TotalSeconds))
        )
        Start-Sleep -Seconds $sleepSeconds
    }
    $elapsedAtTimeout = [int]((Get-Date) - $startedAt).TotalSeconds
    $diagnosticArgs = $awsArgs + @(
        "ssm", "describe-instance-information", "--region", $region,
        "--filters", "Key=InstanceIds,Values=$TargetInstanceId", "--output", "json"
    )
    $instanceDiagnostic = & aws @diagnosticArgs
    if ($LASTEXITCODE -eq 0 -and $instanceDiagnostic) {
        Write-Host "SSM managed-instance diagnostics:"
        Write-Host $instanceDiagnostic
    }
    throw "SSM instance $TargetInstanceId did not become Online; last ping=$pingStatus, elapsed=${elapsedAtTimeout}s, timeout=${SsmWaitTimeoutSeconds}s."
}

function ConvertTo-GzipBase64 {
    param([Parameter(Mandatory = $true)][string]$Text)

    $inputBytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
    $outputStream = New-Object System.IO.MemoryStream
    $gzipStream = [System.IO.Compression.GzipStream]::new(
        $outputStream,
        [System.IO.Compression.CompressionMode]::Compress,
        $true
    )
    $gzipStream.Write($inputBytes, 0, $inputBytes.Length)
    $gzipStream.Dispose()
    $encoded = [Convert]::ToBase64String($outputStream.ToArray())
    $outputStream.Dispose()
    return $encoded
}

function Write-SsmInvocationDiagnostics {
    param(
        [Parameter(Mandatory = $true)][string]$CommandId,
        [Parameter(Mandatory = $true)][string]$TargetInstanceId
    )

    $diagnosticArgs = $awsArgs + @(
        "ssm", "get-command-invocation", "--region", $region,
        "--command-id", $CommandId, "--instance-id", $TargetInstanceId,
        "--query", "{Status:Status,StatusDetails:StatusDetails,ResponseCode:ResponseCode,StandardOutputContent:StandardOutputContent,StandardErrorContent:StandardErrorContent}",
        "--output", "json"
    )
    $diagnosticJson = & aws @diagnosticArgs
    if ($LASTEXITCODE -ne 0 -or -not $diagnosticJson) {
        Write-Host "Could not retrieve SSM invocation diagnostics for $CommandId."
        return
    }

    $diagnostic = $diagnosticJson | ConvertFrom-Json
    Write-Host "SSM status: $($diagnostic.Status) ($($diagnostic.StatusDetails)); response code: $($diagnostic.ResponseCode)"
    if ($diagnostic.StandardOutputContent -and $diagnostic.StandardOutputContent -ne "None") {
        Write-Host "--- SSM stdout ---"
        Write-Host $diagnostic.StandardOutputContent
    }
    if ($diagnostic.StandardErrorContent -and $diagnostic.StandardErrorContent -ne "None") {
        Write-Host "--- SSM stderr ---"
        Write-Host $diagnostic.StandardErrorContent
    }
}

function Invoke-SsmVerifier {
    param(
        [Parameter(Mandatory = $true)][string]$TargetInstanceId,
        [Parameter(Mandatory = $true)][string[]]$RemoteArguments,
        [Parameter(Mandatory = $true)][string]$Comment
    )

    $remoteScript = [System.IO.File]::ReadAllText($scriptPath)
    $scriptBase64 = ConvertTo-GzipBase64 -Text $remoteScript
    $argumentText = $RemoteArguments -join " "
    $command = "printf '%s' '$scriptBase64' | base64 -d | gzip -dc | bash -s -- $argumentText"
    $request = [ordered]@{
        DocumentName   = "AWS-RunShellScript"
        InstanceIds    = @($TargetInstanceId)
        Parameters     = @{ commands = @($command) }
        Comment        = $Comment
        TimeoutSeconds = [Math]::Min(3600, $ServiceWaitTimeoutSeconds + $StorageWaitTimeoutSeconds + 180)
    }
    $requestPath = Join-Path $env:TEMP ("huellamap-ssm-" + [guid]::NewGuid().ToString("N") + ".json")
    $json = ConvertTo-Json -InputObject $request -Depth 10 -Compress
    [System.IO.File]::WriteAllText($requestPath, $json, (New-Object System.Text.UTF8Encoding($false)))

    try {
        $sendArgs = $awsArgs + @(
            "ssm", "send-command", "--region", $region,
            "--cli-input-json", "file://$requestPath",
            "--query", "Command.CommandId", "--output", "text"
        )
        $sendOutput = & aws @sendArgs
        $sendExitCode = $LASTEXITCODE
        $commandId = ($sendOutput -join "").Trim()
        if ($sendExitCode -ne 0 -or -not $commandId) {
            throw "Failed to send SSM verification command to $TargetInstanceId."
        }
        Write-Host "SSM command $commandId sent to $TargetInstanceId; polling every 10 seconds (timeout ${SsmWaitTimeoutSeconds}s)."

        $deadline = (Get-Date).AddSeconds($SsmWaitTimeoutSeconds)
        $startedAt = Get-Date
        $nextProgress = $startedAt.AddSeconds(10)
        $status = "Pending"
        while ((Get-Date) -lt $deadline) {
            $statusArgs = $awsArgs + @(
                "ssm", "get-command-invocation", "--region", $region,
                "--command-id", $commandId, "--instance-id", $TargetInstanceId,
                "--query", "Status", "--output", "text"
            )
            $statusOutput = & aws @statusArgs 2>$null
            if ($LASTEXITCODE -eq 0 -and $statusOutput) {
                $status = $statusOutput.Trim()
            }
            if ($status -in @("Success", "Failed", "TimedOut", "Cancelled", "DeliveryTimedOut", "ExecutionTimedOut", "Undeliverable", "Terminated")) {
                break
            }
            if ((Get-Date) -ge $nextProgress) {
                $elapsed = [int]((Get-Date) - $startedAt).TotalSeconds
                Write-Host "[ssm] command ${commandId}: status=$status elapsed=${elapsed}s"
                $nextProgress = (Get-Date).AddSeconds(10)
            }
            $sleepSeconds = [Math]::Min(
                $PollIntervalSeconds,
                [Math]::Max(1, [int][Math]::Ceiling(($nextProgress - (Get-Date)).TotalSeconds))
            )
            Start-Sleep -Seconds $sleepSeconds
        }
        $elapsedSeconds = [int]((Get-Date) - $startedAt).TotalSeconds
        $terminalStatuses = @("Success", "Failed", "TimedOut", "Cancelled", "DeliveryTimedOut", "ExecutionTimedOut", "Undeliverable", "Terminated")
        if ($status -notin $terminalStatuses) {
            Write-Host "SSM command $commandId exceeded its local timeout; last status=$status, elapsed=${elapsedSeconds}s."
            Write-SsmInvocationDiagnostics -CommandId $commandId -TargetInstanceId $TargetInstanceId
            throw "SSM command $commandId did not complete within ${SsmWaitTimeoutSeconds}s."
        }

        if ($status -ne "Success") {
            Write-SsmInvocationDiagnostics -CommandId $commandId -TargetInstanceId $TargetInstanceId
            throw "SSM verification command $commandId failed with status $status after ${elapsedSeconds}s."
        }
        Write-SsmInvocationDiagnostics -CommandId $commandId -TargetInstanceId $TargetInstanceId
    }
    finally {
        Remove-Item -LiteralPath $requestPath -Force -ErrorAction SilentlyContinue
    }
}

if (-not $InstanceId) {
    $resolveArgs = $awsArgs + @(
        "ec2", "describe-instances", "--region", $region,
        "--filters", "Name=tag:Name,Values=huellamap-$Environment-data", "Name=instance-state-name,Values=running",
        "--query", "Reservations[0].Instances[0].InstanceId", "--output", "text"
    )
    $InstanceId = (& aws @resolveArgs).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $InstanceId -or $InstanceId -eq "None") {
        throw "Could not resolve a running data instance for $Environment."
    }
}

$dataDescribeArgs = $awsArgs + @("ec2", "describe-instances", "--region", $region, "--instance-ids", $InstanceId, "--output", "json")
$dataDescribe = (& aws @dataDescribeArgs | ConvertFrom-Json)
if ($LASTEXITCODE -ne 0 -or -not $dataDescribe.Reservations[0].Instances[0]) {
    throw "Could not verify data instance $InstanceId."
}
$dataInstance = $dataDescribe.Reservations[0].Instances[0]
$nameTag = ($dataInstance.Tags | Where-Object { $_.Key -eq "Name" } | Select-Object -First 1).Value
if ($dataInstance.State.Name -ne "running" -or $nameTag -ne "huellamap-$Environment-data") {
    throw "Instance $InstanceId is not the running $Environment data instance."
}

Write-Host "Waiting for data instance $InstanceId to become SSM Online..."
Wait-SsmManagedInstance -TargetInstanceId $InstanceId
Invoke-SsmVerifier -TargetInstanceId $InstanceId -RemoteArguments @(
    "data", $Environment, "$StorageWaitTimeoutSeconds", "$ServiceWaitTimeoutSeconds", "$PollIntervalSeconds"
) -Comment "HuellaMap HM-21 data service verification"

$privateIp = $dataInstance.PrivateIpAddress
$appResolveArgs = $awsArgs + @(
    "ec2", "describe-instances", "--region", $region,
    "--filters", "Name=tag:Name,Values=huellamap-$Environment-app", "Name=instance-state-name,Values=running",
    "--query", "Reservations[*].Instances[*].InstanceId", "--output", "text"
)
$appIdsText = (& aws @appResolveArgs).Trim()
if ($LASTEXITCODE -ne 0 -or -not $privateIp -or -not $appIdsText -or $appIdsText -eq "None") {
    throw "Could not resolve the data private IP or running application instances."
}

foreach ($appId in ($appIdsText -split '\s+')) {
    if (-not $appId) { continue }
    Write-Host "Waiting for application instance $appId to become SSM Online..."
    Wait-SsmManagedInstance -TargetInstanceId $appId
    Invoke-SsmVerifier -TargetInstanceId $appId -RemoteArguments @("app", $Environment, $privateIp) `
        -Comment "HuellaMap HM-21 application-to-data verification"
}
