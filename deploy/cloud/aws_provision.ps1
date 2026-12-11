param(
    [string]$Region = "ap-southeast-2",
    [string]$InstanceType = "t3.micro",
    [string]$KeyName = "ragops-aws-key",
    [string]$Name = "ragops-backend"
)

$ErrorActionPreference = "Stop"
$aws = Join-Path $env:LOCALAPPDATA "Programs\Amazon\AWSCLIV2\aws.exe"
if (-not (Test-Path $aws)) { throw "AWS CLI not found at $aws" }
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$keyDir = Join-Path $PSScriptRoot "keys"
New-Item -ItemType Directory -Force -Path $keyDir | Out-Null
$keyPath = Join-Path $keyDir "$KeyName.pem"

Write-Host "== Verifying AWS identity =="
& $aws sts get-caller-identity --region $Region --output json | Out-String | Write-Host

Write-Host "== Finding default VPC/subnet and Ubuntu 22.04 AMI =="
$vpc = (& $aws ec2 describe-vpcs --region $Region --filters Name=isDefault,Values=true `
        --query "Vpcs[0].VpcId" --output text).Trim()
if (-not $vpc -or $vpc -eq "None") { throw "No default VPC in $Region" }
$subnet = (& $aws ec2 describe-subnets --region $Region `
        --filters "Name=vpc-id,Values=$vpc" Name=default-for-az,Values=true `
        --query "Subnets[0].SubnetId" --output text).Trim()
$ami = (& $aws ec2 describe-images --region $Region --owners 099720109477 `
        --filters "Name=name,Values=ubuntu/images/hvm-ssd/ubuntu-jammy-22.04-amd64-server-*" `
                  "Name=state,Values=available" `
        --query "sort_by(Images,&CreationDate)[-1].ImageId" --output text).Trim()
if (-not $ami -or $ami -eq "None") { throw "Could not resolve Ubuntu 22.04 AMI" }
Write-Host "VPC=$vpc Subnet=$subnet AMI=$ami"

Write-Host "== Key pair =="
if (-not (Test-Path $keyPath)) {
    $material = (& $aws ec2 create-key-pair --region $Region --key-name $KeyName `
                --query KeyMaterial --output text)
    [System.IO.File]::WriteAllText($keyPath, $material, (New-Object System.Text.UTF8Encoding($false)))
    & icacls $keyPath /inheritance:r /grant:r "$($env:USERNAME):(R)" | Out-Null
    Write-Host "Created key: $keyPath"
} else {
    Write-Host "Using existing key file: $keyPath (AWS key name $KeyName)"
}

Write-Host "== Security group =="
$sg = (& $aws ec2 describe-security-groups --region $Region `
        --filters "Name=group-name,Values=ragops-sg" "Name=vpc-id,Values=$vpc" `
        --query "SecurityGroups[0].GroupId" --output text 2>$null).Trim()
if (-not $sg -or $sg -eq "None") {
    $sg = (& $aws ec2 create-security-group --region $Region --group-name ragops-sg `
            --description "RAGOps API/Grafana/SSH" --vpc-id $vpc --query GroupId --output text).Trim()
    Write-Host "Created security group $sg"
}
$myip = "0.0.0.0/0"
try { $myip = (Invoke-RestMethod -Uri "https://checkip.amazonaws.com" -TimeoutSec 15).Trim() + "/32" } catch {}
# Use simple arguments: PowerShell strips quotes from JSON native arguments.
& $aws ec2 authorize-security-group-ingress --region $Region --group-id $sg `
    --protocol tcp --port 22 --cidr $myip 2>$null | Out-Null
& $aws ec2 authorize-security-group-ingress --region $Region --group-id $sg `
    --protocol tcp --port 80 --cidr 0.0.0.0/0 2>$null | Out-Null
& $aws ec2 authorize-security-group-ingress --region $Region --group-id $sg `
    --protocol tcp --port 443 --cidr 0.0.0.0/0 2>$null | Out-Null

Write-Host "== Launching $InstanceType =="
$userDataScript = Get-Content -Raw (Join-Path $PSScriptRoot "user-data.sh")
$userData = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($userDataScript))
$runParams = @{
    ImageId = $ami
    InstanceType = $InstanceType
    KeyName = $KeyName
    SecurityGroupIds = @($sg)
    SubnetId = $subnet
    UserData = $userData
    BlockDeviceMappings = @(
        @{ DeviceName = "/dev/sda1"; Ebs = @{ VolumeSize = 20; VolumeType = "gp3"; DeleteOnTermination = $true } }
    )
    TagSpecifications = @(
        @{ ResourceType = "instance"; Tags = @(@{ Key = "Name"; Value = $Name }) }
    )
}
$runJsonPath = Join-Path $PSScriptRoot "run-instances.json"
$runParams | ConvertTo-Json -Depth 12 | Set-Content -Encoding ascii -Path $runJsonPath
$runJsonUri = "file://" + ($runJsonPath -replace "\\", "/")
$instanceId = (& $aws ec2 run-instances --region $Region --cli-input-json $runJsonUri `
    --query "Instances[0].InstanceId" --output text).Trim()
if (-not $instanceId -or $instanceId -eq "None") { throw "run-instances did not return an instance id" }
Write-Host "Instance: $instanceId"
& $aws ec2 wait instance-running --region $Region --instance-ids $instanceId
& $aws ec2 wait instance-status-ok --region $Region --instance-ids $instanceId

Write-Host "== Allocating Elastic IP =="
$allocation = (& $aws ec2 allocate-address --region $Region --domain vpc `
                --query AllocationId --output text).Trim()
& $aws ec2 associate-address --region $Region --instance-id $instanceId `
    --allocation-id $allocation | Out-Null
$publicIp = (& $aws ec2 describe-instances --region $Region --instance-ids $instanceId `
    --query "Reservations[0].Instances[0].PublicIpAddress" --output text).Trim()

$result = [ordered]@{
    Region = $Region
    InstanceId = $instanceId
    InstanceType = $InstanceType
    PublicIp = $publicIp
    KeyPath = $keyPath
    SecurityGroup = $sg
    ElasticIpAllocation = $allocation
}
$result | ConvertTo-Json | Tee-Object -FilePath (Join-Path $PSScriptRoot "aws_instance.json") | Write-Host
Write-Host "Wait ~60-120 s for user-data (Docker/Caddy/swap), then deploy over SSH."
