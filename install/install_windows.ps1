# bits-autologin one-time installer for Windows.
# Run from the repo folder:
#   powershell -ExecutionPolicy Bypass -File install\install_windows.ps1
# Installs into %LOCALAPPDATA%\bits-autologin\venv, asks for your BITS ID + password once
# (password goes to Windows Credential Manager only), registers the background task,
# then does a test login.
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$home_ = Join-Path $env:LOCALAPPDATA "bits-autologin"
$venv = Join-Path $home_ "venv"
$py = Join-Path $venv "Scripts\python.exe"

Write-Host "== bits-autologin installer =="

# 1. Find Python 3.9+
function Test-Py($exe, $pre) {
    try { (& $exe @pre -c "import sys; print(sys.version_info >= (3, 9))" 2>$null) -eq "True" } catch { $false }
}
$base = $null; $pre = @()
if (Test-Py "py" @("-3")) { $base = "py"; $pre = @("-3") }
elseif (Test-Py "python" @()) { $base = "python" }
if (-not $base) {
    Write-Host "Python 3.9+ not found. Install it from https://www.python.org/downloads/ and re-run." -ForegroundColor Red
    exit 1
}

# 2. Virtual env + dependencies (short path avoids Windows MAX_PATH issues)
if (Get-ScheduledTask -TaskName "bits-autologin" -ErrorAction SilentlyContinue) {
    # Disable first so the 1-minute watchdog can't restart the old code mid-upgrade;
    # `install` below re-registers the task enabled.
    schtasks /Change /TN bits-autologin /DISABLE 2>$null | Out-Null
    schtasks /End /TN bits-autologin 2>$null | Out-Null
}
New-Item -ItemType Directory -Force $home_ | Out-Null
if (-not (Test-Path $py)) {
    Write-Host "Creating virtual environment in $venv ..."
    & $base @pre -m venv $venv
}
Write-Host "Installing dependencies ..."
# Build from a short path: setuptools builds inside the source tree, which breaks
# when the repo sits deep enough to hit Windows' 260-char path limit.
$stage = Join-Path $home_ "src"
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force $stage | Out-Null
foreach ($item in "pyproject.toml", "README.md", "LICENSE", "src") {
    Copy-Item -Recurse (Join-Path $repo $item) $stage
}
& $py -m pip install --quiet --disable-pip-version-check --upgrade $stage
if ($LASTEXITCODE -ne 0) { Write-Host "pip install failed." -ForegroundColor Red; exit 1 }

# 3. Credentials (interactive, hidden prompt; password -> Credential Manager only)
& $py -m bits_autologin setup
if ($LASTEXITCODE -ne 0) { exit 1 }

# 4. Background task
& $py -m bits_autologin install
if ($LASTEXITCODE -ne 0) { exit 1 }

# 5. Test login
Write-Host "Testing login ..."
& $py -m bits_autologin once --test
if ($LASTEXITCODE -eq 0) {
    Write-Host "Done. It now runs in the background; nothing else to do." -ForegroundColor Green
} else {
    Write-Host "Test login failed. Check: $py -m bits_autologin status" -ForegroundColor Yellow
}
