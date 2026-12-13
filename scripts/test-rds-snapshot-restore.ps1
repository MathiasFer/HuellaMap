[CmdletBinding()]
param([switch]$Execute)

$ErrorActionPreference = 'Stop'
$profileName = 'huellamap-qa'
$region = 'us-east-1'
$account = '485209667102'
$source = 'huellamap-qa-postgres'
$restoreName = 'huellamap-qa-restore-drill-' + [DateTime]::UtcNow.ToString('yyMMddHHmmss')

function Invoke-QaAwsJson {
    param([Parameter(Mandatory)][string[]]$Arguments)
    $result = & aws --profile $profileName --region $region --output json @Arguments
    if ($LASTEXITCODE -ne 0) { throw "AWS operation failed: $($Arguments[0]) $($Arguments[1])" }
    $result | ConvertFrom-Json -Depth 40
}

$caller = Invoke-QaAwsJson @('sts', 'get-caller-identity')
if ($caller.Account -ne $account) { throw 'Unexpected AWS account' }
$instance = (Invoke-QaAwsJson @('rds', 'describe-db-instances', '--db-instance-identifier', $source)).DBInstances[0]
if ($instance.DBInstanceStatus -ne 'available' -or $instance.PubliclyAccessible -or -not $instance.StorageEncrypted) {
    throw 'The QA source must be available, private and encrypted'
}
$snapshot = (Invoke-QaAwsJson @('rds', 'describe-db-snapshots', '--db-instance-identifier', $source, '--snapshot-type', 'automated')).DBSnapshots |
    Where-Object { $_.Status -eq 'available' -and $_.Encrypted } |
    Sort-Object SnapshotCreateTime -Descending |
    Select-Object -First 1
if (-not $snapshot -or $snapshot.DBSnapshotIdentifier -notlike "rds:${source}-*") { throw 'No eligible automated snapshot' }

$vpcId = $instance.DBSubnetGroup.VpcId
$groups = (Invoke-QaAwsJson @('ec2', 'describe-security-groups', '--filters', "Name=vpc-id,Values=$vpcId", 'Name=group-name,Values=huellamap-qa-reports-fargate')).SecurityGroups
if (@($groups).Count -ne 1 -or $groups[0].IpPermissions.Count -ne 0) { throw 'The restore requires an isolated security group without inbound rules' }
$groupId = $groups[0].GroupId
Write-Output "Selected encrypted automated snapshot $($snapshot.DBSnapshotIdentifier) for $restoreName."
if (-not $Execute) { return }

$restoreArgs = @(
    'rds', 'restore-db-instance-from-db-snapshot',
    '--db-instance-identifier', $restoreName, '--db-snapshot-identifier', $snapshot.DBSnapshotIdentifier,
    '--db-instance-class', $instance.DBInstanceClass,
    '--db-subnet-group-name', $instance.DBSubnetGroup.DBSubnetGroupName,
    '--vpc-security-group-ids', $groupId,
    '--db-parameter-group-name', $instance.DBParameterGroups[0].DBParameterGroupName,
    '--no-publicly-accessible', '--no-multi-az', '--no-deletion-protection',
    '--tags', 'Key=Purpose,Value=HM36RestoreDrill'
)
$started = $false
try {
    $temporary = (Invoke-QaAwsJson $restoreArgs).DBInstance
    if ($temporary.DBInstanceIdentifier -ne $restoreName) { throw 'Unexpected restore identifier' }
    $started = $true
    & aws --profile $profileName --region $region rds wait db-instance-available --db-instance-identifier $restoreName
    if ($LASTEXITCODE -ne 0) { throw 'Temporary restore did not become available' }
    $result = (Invoke-QaAwsJson @('rds', 'describe-db-instances', '--db-instance-identifier', $restoreName)).DBInstances[0]
    if ($result.PubliclyAccessible -or -not $result.StorageEncrypted -or
        @($result.VpcSecurityGroups).Count -ne 1 -or $result.VpcSecurityGroups[0].VpcSecurityGroupId -ne $groupId) {
        throw 'Temporary restore isolation check failed'
    }
    Write-Output "Temporary PostgreSQL $($result.EngineVersion) instance became available with private encrypted storage."
} finally {
    if ($started -and $restoreName -match '^huellamap-qa-restore-drill-[0-9]{12}$') {
        Invoke-QaAwsJson @('rds', 'delete-db-instance', '--db-instance-identifier', $restoreName,
                         '--skip-final-snapshot', '--delete-automated-backups') | Out-Null
        & aws --profile $profileName --region $region rds wait db-instance-deleted --db-instance-identifier $restoreName
        if ($LASTEXITCODE -ne 0) { throw "Cleanup not confirmed for $restoreName" }
        Write-Output "Deleted only the temporary restore instance $restoreName."
    }
}
