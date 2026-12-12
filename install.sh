#!/bin/sh
# VoiceVault installer for macOS and Linux.
#   curl -LsSf https://raw.githubusercontent.com/OWNER/voicevault/main/install.sh | sh
#
# Installs uv (if missing), then VoiceVault as a command-line tool (with NVIDIA
# GPU extras on Linux when nvidia-smi is present) and downloads the default
# speech model. No root, account or API key needed.
set -eu

REPO="${VOICEVAULT_REPO:-OWNER/voicevault}"
say() { printf '\033[36m==> %s\033[0m\n' "$1"; }

if ! command -v uv >/dev/null 2>&1; then
  say "Installing uv (Python package manager, from astral.sh)"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  PATH="$HOME/.local/bin:$PATH"
fi

EXTRA=""
if [ "$(uname -s)" = "Linux" ] && command -v nvidia-smi >/dev/null 2>&1; then
  say "NVIDIA GPU found: including GPU support for the Whisper engine"
  EXTRA="[gpu]"
fi

if [ "$(uname -s)" = "Linux" ] && ! ldconfig -p 2>/dev/null | grep -q libportaudio; then
  say "Note: recording from the terminal needs PortAudio (e.g. sudo apt install libportaudio2)."
  say "      The web UI records through the browser and works without it."
fi

say "Installing VoiceVault"
if ! uv tool install --python 3.12 --force "voicevault${EXTRA}"; then
  say "Not on PyPI yet; installing from GitHub (${REPO})"
  uv tool install --python 3.12 --force "voicevault${EXTRA} @ git+https://github.com/${REPO}"
fi
uv tool update-shell >/dev/null 2>&1 || true
PATH="$HOME/.local/bin:$PATH"

say "Downloading the default speech model (about 660 MB, once)"
voicevault download

printf '\n\033[32mVoiceVault is installed.\033[0m Open a new terminal and try:\n'
echo "  voicevault serve        # web UI in your browser"
echo "  voicevault record       # record from the microphone"
echo "  voicevault doctor       # check hardware and models"
