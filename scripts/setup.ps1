[CmdletBinding()]
param(
    [switch]$SkipVoiceModel
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "=== Nova local setup ===" -ForegroundColor Cyan

# Prefer the Python 3.11 launcher; Nova supports Python 3.11+.
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3.11 --version
    if ($LASTEXITCODE -ne 0) {
        throw "Python 3.11 was not found. Install Python 3.11 or newer, then rerun this script."
    }
    & py -3.11 -m venv .venv
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonVersion = & python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
    if ([version]$PythonVersion -lt [version]"3.11") {
        throw "Nova requires Python 3.11 or newer. Found Python $PythonVersion."
    }
    & python -m venv .venv
} else {
    throw "Python was not found. Install Python 3.11+ and ensure it is on PATH."
}

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    throw "Virtual environment creation failed: $VenvPython"
}

Write-Host "Installing Nova and all dependencies from requirements.txt..." -ForegroundColor Cyan
& $VenvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "Could not upgrade pip." }
& $VenvPython -m pip install -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }

if (-not $SkipVoiceModel) {
    $ModelName = "vosk-model-small-en-in-0.4"
    $ModelsDir = Join-Path $Root "models"
    $ModelPath = Join-Path $ModelsDir $ModelName
    $ZipPath = Join-Path $ModelsDir "$ModelName.zip"
    $ModelUrl = "https://alphacephei.com/vosk/models/$ModelName.zip"

    New-Item -ItemType Directory -Force -Path $ModelsDir | Out-Null
    if (-not (Test-Path $ModelPath)) {
        Write-Host "Downloading the Vosk Indian-English offline speech model (~36 MB)..." -ForegroundColor Cyan
        Invoke-WebRequest -Uri $ModelUrl -OutFile $ZipPath
        Expand-Archive -LiteralPath $ZipPath -DestinationPath $ModelsDir -Force
        Remove-Item $ZipPath -Force
    } else {
        Write-Host "Vosk speech model already exists; skipping download."
    }

    [Environment]::SetEnvironmentVariable("NOVA_VOSK_MODEL", $ModelPath, "User")
    $env:NOVA_VOSK_MODEL = $ModelPath
    Write-Host "Configured NOVA_VOSK_MODEL=$ModelPath" -ForegroundColor Green
} else {
    Write-Host "Skipped Vosk model download. Set NOVA_VOSK_MODEL before using voice input."
}

Write-Host ""
Write-Host "Nova setup complete." -ForegroundColor Green
Write-Host "Activate the environment with: .\.venv\Scripts\Activate.ps1"
Write-Host "Start the desktop app with: .\.venv\Scripts\nova.exe --desktop"
Write-Host "Run tests with: .\.venv\Scripts\python.exe -m pytest"
