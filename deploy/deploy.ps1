<#
.SYNOPSIS
  Deploy (or update) the downloader to a Linux VM over SSH.

.EXAMPLE
  # first deploy: creates .env with random secret paths
  .\deploy\deploy.ps1 -Server ubuntu@203.0.113.10 -Key C:\keys\oracle.key -Domain myname.duckdns.org -DuckToken xxxxxxxx

.EXAMPLE
  # later updates (re-uses .env)
  .\deploy\deploy.ps1 -Server ubuntu@203.0.113.10 -Key C:\keys\oracle.key
#>
param(
    [Parameter(Mandatory)][string]$Server,
    [Parameter(Mandatory)][string]$Key,
    [string]$Domain,
    [string]$DuckToken = "",
    [string]$RemoteDir = "downloader"
)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$envFile = Join-Path $root ".env"

function New-Slug([int]$n) {
    $chars = "abcdefghijkmnpqrstuvwxyz23456789"
    $bytes = New-Object byte[] $n
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
}

function Read-EnvValue([string]$name) {
    $line = Get-Content $envFile | Where-Object { $_ -match "^$name=" } | Select-Object -First 1
    if ($line) { $line.Substring($name.Length + 1) } else { "" }
}

if (-not (Test-Path $envFile)) {
    if (-not $Domain) { throw "No .env yet. Pass -Domain yourname.duckdns.org (and -DuckToken) for the first deploy." }
    $sub = $Domain -replace "\.duckdns\.org$", ""
    $values = @{
        "DOMAIN"            = $Domain
        "BASE_PATH"         = "/" + (New-Slug 12)
        "SETTINGS_PATH"     = "settings-" + (New-Slug 10)
        "DUCKDNS_SUBDOMAIN" = $sub
        "DUCKDNS_TOKEN"     = $DuckToken
        "COMPOSE_PROFILES"  = $(if ($DuckToken) { "duckdns" } else { "" })
    }
    $lines = Get-Content (Join-Path $root ".env.example") | ForEach-Object {
        if ($_ -match "^([A-Z_]+)=" -and $values.ContainsKey($Matches[1])) { "$($Matches[1])=$($values[$Matches[1]])" } else { $_ }
    }
    [IO.File]::WriteAllText($envFile, (($lines -join "`n") + "`n"))
    Write-Host ">> created .env with secret paths (keep this file private)"
}

# OpenSSH on Windows refuses keys that other users can read.
icacls $Key /inheritance:r /grant:r "$($env:USERNAME):R" | Out-Null

$bundle = Join-Path $env:TEMP "downloader-bundle.tgz"
Write-Host ">> packing"
tar -czf $bundle --exclude=__pycache__ -C $root app requirements.txt Dockerfile docker-compose.yml Caddyfile .dockerignore .env deploy/server-setup.sh deploy/entrypoint.sh
if ($LASTEXITCODE) { throw "tar failed" }

$sshOpts = @("-i", $Key, "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=30")
Write-Host ">> uploading to $Server"
scp @sshOpts $bundle "${Server}:~/downloader-bundle.tgz"
if ($LASTEXITCODE) { throw "scp failed" }

$remote = @"
set -e
mkdir -p ~/$RemoteDir/data
tar xzf ~/downloader-bundle.tgz -C ~/$RemoteDir
sed -i 's/\r$//' ~/$RemoteDir/.env ~/$RemoteDir/deploy/server-setup.sh
sudo bash ~/$RemoteDir/deploy/server-setup.sh
sudo chown -R 1000:1000 ~/$RemoteDir/data
cd ~/$RemoteDir
sudo docker compose up -d --build --remove-orphans
sudo docker image prune -f >/dev/null
sudo docker compose ps
"@ -replace "`r", ""
Write-Host ">> installing and starting on the server (first run takes a few minutes)"
ssh @sshOpts $Server $remote
if ($LASTEXITCODE) { throw "remote deploy failed" }

$d = Read-EnvValue "DOMAIN"; $b = Read-EnvValue "BASE_PATH"; $s = Read-EnvValue "SETTINGS_PATH"
Write-Host ""
Write-Host "Deployed. Bookmark these (they are your 'password'):" -ForegroundColor Green
Write-Host "  App:      https://$d$b/"
Write-Host "  Settings: https://$d$b/$s"
Write-Host "HTTPS certificates can take a minute on the very first start."
