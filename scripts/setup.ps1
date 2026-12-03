[CmdletBinding()]
param(
    [switch]$SkipVoiceModel,
    # Optional: SHA-256 of the model zip (from the Vosk model page). The download is rejected on mismatch.
    [string]$ModelSha256
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
Write-Host "=== Nova local setup ===" -ForegroundColor Cyan

if (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonVersion = & py -3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
    if ($LASTEXITCODE -ne 0 -or [version]$PythonVersion -lt [version]"3.11") {
        throw "Nova requires Python 3.11 or newer. Install a supported Python version."
    }
    & py -3 -m venv .venv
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
if (-not (Test-Path $VenvPython)) { throw "Virtual environment creation failed." }

Write-Host "Installing Nova and all Python dependencies..." -ForegroundColor Cyan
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
        Write-Host "Downloading the Vosk Indian-English offline speech model..." -ForegroundColor Cyan
        Invoke-WebRequest -Uri $ModelUrl -OutFile $ZipPath
        $ActualHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $ZipPath).Hash
        Write-Host "Downloaded model SHA-256: $ActualHash"
        if ($ModelSha256 -and ($ActualHash -ne $ModelSha256.ToUpper())) {
            Remove-Item $ZipPath -Force
            throw "Model checksum mismatch. Expected $ModelSha256 but got $ActualHash."
        }
        Expand-Archive -LiteralPath $ZipPath -DestinationPath $ModelsDir -Force
        Remove-Item $ZipPath -Force
    }
    [Environment]::SetEnvironmentVariable("NOVA_VOSK_MODEL", $ModelPath, "User")
    $env:NOVA_VOSK_MODEL = $ModelPath
    Write-Host "Configured NOVA_VOSK_MODEL=$ModelPath" -ForegroundColor Green
} else {
    Write-Host "Skipped Vosk model. Set NOVA_VOSK_MODEL before using voice input."
}
Write-Host ""
Write-Host "Nova setup complete." -ForegroundColor Green
Write-Host "Activate: .\.venv\Scripts\Activate.ps1"
Write-Host "Launch:   .\.venv\Scripts\nova.exe --desktop"
Write-Host "Tests:    .\.venv\Scripts\python.exe -m pytest"
