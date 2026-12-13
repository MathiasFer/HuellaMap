# QA private n8n deployment

The data host binds the editor on loopback port 5678. The separate systemd proxy listens on the data host private IP on TCP 8443 and serves only POST /webhook/huellamap-report. Terraform allows TCP 8443 only from the QA application security group. The existing n8n Header Auth credential still authorizes events.

## Deploy from PowerShell

Run from the repository root with a valid huellamap-qa profile and verify that STS returns account 485209667102. Provision missing automation secrets using scripts/provision-n8n-secrets.ps1 with -Environment qa -AwsProfile huellamap-qa -AutoGenerate, then run:

~~~powershell
& 'C:/Program Files/Git/bin/bash.exe' scripts/deploy-n8n.sh --environment qa --mode all --instance-id i-097893165309ce99f

$qaProfile = 'huellamap-qa'
$qaRegion = 'us-east-1'
$dataTarget = 'i-097893165309ce99f'
if ((aws sts get-caller-identity --profile $qaProfile --region $qaRegion --query Account --output text) -ne '485209667102') { throw 'Unexpected AWS account' }
$proxyScript = (Get-Content scripts/n8n-proxy-qa.sh -Raw).Replace("`r`n", "`n")
$proxyPayload = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($proxyScript))
$proxyFile = New-TemporaryFile
try {
    @{ commands = @("printf '%s' '$proxyPayload' | base64 -d | bash"); executionTimeout = @('300') } |
        ConvertTo-Json -Compress | Set-Content -LiteralPath $proxyFile.FullName -Encoding ascii
    $proxyId = aws ssm send-command --profile $qaProfile --region $qaRegion --instance-ids $dataTarget --document-name AWS-RunShellScript --parameters "file://$($proxyFile.FullName)" --query Command.CommandId --output text
    if ($LASTEXITCODE -ne 0) { throw 'Proxy command submission failed' }
    aws ssm wait command-executed --profile $qaProfile --region $qaRegion --command-id $proxyId --instance-id $dataTarget
    if ($LASTEXITCODE -ne 0) { throw 'Inspect the proxy command status in SSM' }
} finally {
    Remove-Item -LiteralPath $proxyFile.FullName
}
~~~

Use the QA platform backend and QA env.tfvars to review the Terraform plan. Opening port 8443 requires only the matching application egress and data ingress rules. Normal QA plans retain the Reports HTTP API. Set reports_http_api=null explicitly if a separately approved API rollback requires its removal.

## Private editor

Install the AWS Session Manager plugin, run the following command and open http://localhost:5680 while the session runs. Complete the one-time owner setup through this tunnel if prompted, then close it when finished.

~~~powershell
aws ssm start-session --profile huellamap-qa --region us-east-1 --target i-097893165309ce99f --document-name AWS-StartPortForwardingSession --parameters 'portNumber=["5678"],localPortNumber=["5680"]'
~~~

## HM-37 Reports integration

After approving a Reports image with HM-34, configure N8N_ENABLED=true, N8N_ALLOW_INSECURE_INTERNAL=false and N8N_WEBHOOK_URL=https://10.10.10.10:8443/webhook/huellamap-report. Map N8N_WEBHOOK_SECRET from /huellamap/qa/automation/N8N_WEBHOOK_SECRET at runtime only. Read the public certificate from /huellamap/qa/automation/N8N_WEBHOOK_CA_PEM. Compare its SHA-256 fingerprint with the proxy deployment output before trusting it. Copy the Reports JRE default cacerts truststore, import this certificate under a QA-specific alias, and mount the merged store read-only for Reports. Configure Reports JAVA_TOOL_OPTIONS with -Djavax.net.ssl.trustStore pointing to the mounted store, preserving its existing options. Test both public CA trust and n8n private CA trust. Verify a real Reports-generated synthetic event through the outbox, consumer and n8n workflow before enabling the integration broadly.

## Rollback

Keep Reports integration disabled. Send systemctl disable --now huellamap-n8n-proxy via SSM to the data host. If necessary, stop only the n8n container with docker stop huellamap-qa-n8n on that host. Remove only 8443 from QA data_ports, review the plan for the two rule removals, and apply that reviewed plan. Retain the EBS-backed n8n data and CA directories and the existing SSM parameters so the deployment can be restored.
