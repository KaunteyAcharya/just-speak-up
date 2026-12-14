# JuSpeakUp installer for Windows.
#   irm https://raw.githubusercontent.com/KaunteyAcharya/just-speak-up/main/install.ps1 | iex
#
# Installs uv (if missing), then JuSpeakUp as a command-line tool, with the
# NVIDIA GPU extras when an NVIDIA GPU is present, and downloads the default
# speech model. Nothing needs admin rights, an account or an API key.

$ErrorActionPreference = "Stop"
$Repo = if ($env:JUSPEAKUP_REPO) { $env:JUSPEAKUP_REPO } else { "KaunteyAcharya/just-speak-up" }

function Say($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Say "Installing uv (Python package manager, from astral.sh)"
    powershell -ExecutionPolicy ByPass -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}

$Extra = ""
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    Say "NVIDIA GPU found: including GPU support for the Whisper engine"
    $Extra = "[gpu]"
}

Say "Installing JuSpeakUp"
$ok = $true
try { uv tool install --python 3.12 --force "juspeakup$Extra" } catch { $ok = $false }
if (-not $ok -or $LASTEXITCODE -ne 0) {
    Say "Not on PyPI yet; installing from GitHub ($Repo)"
    uv tool install --python 3.12 --force "juspeakup$Extra @ git+https://github.com/$Repo"
}
uv tool update-shell | Out-Null
$env:Path = "$env:USERPROFILE\.local\bin;$env:Path"

Say "Downloading the default speech model (about 660 MB, once)"
juspeakup download

Write-Host ""
Write-Host "JuSpeakUp is installed. Open a new terminal and try:" -ForegroundColor Green
Write-Host "  juspeakup serve        # web UI in your browser"
Write-Host "  juspeakup record       # record from the microphone"
Write-Host "  juspeakup doctor       # check hardware and models"
