#!/usr/bin/env pwsh
# Bootstrap the Open Notebook + Ollama stack on Windows.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1
#
# 1. ensure host Ollama is running
# 2. generate a fresh .env if missing
# 3. docker compose up -d
# 4. python scripts/seed.py
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
Set-Location $root

function Resolve-Python {
    foreach ($name in 'python','python3','py') {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    Write-Error "Python 3.8+ is required. Install it from https://www.python.org/downloads/"
    exit 1
}

function Ensure-EnvFile {
    if (Test-Path '.env') { return }
    Copy-Item '.env.example' '.env'
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $hex = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    (Get-Content '.env') -replace 'replace-me-with-a-random-64-char-hex-string', $hex | Set-Content '.env'
    Write-Host '.env created with a fresh OPEN_NOTEBOOK_ENCRYPTION_KEY.'
}

function Start-HostOllama {
    try {
        Invoke-WebRequest -Uri 'http://localhost:11434/api/tags' -TimeoutSec 2 -UseBasicParsing | Out-Null
        return
    } catch {
        $app = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama app.exe'
        if (Test-Path $app) {
            Write-Host 'Starting host Ollama...'
            Start-Process $app -WindowStyle Hidden
        } else {
            Write-Warning 'Ollama not running and not installed. Get it from https://ollama.com/download'
        }
    }
}

$python = Resolve-Python
Ensure-EnvFile
Start-HostOllama

Write-Host ''
Write-Host 'Bringing up the containers...'
docker compose up -d
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ''
Write-Host 'Auto-configuring Open Notebook...'
& $python (Join-Path $here 'seed.py') @args
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ''
Write-Host 'Open Notebook is ready at http://localhost:8502'
