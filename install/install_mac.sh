#!/usr/bin/env bash
# bits-autologin one-time installer for macOS.
# Run from the repo folder:   bash install/install_mac.sh
# Installs into ~/Library/Application Support/bits-autologin/venv, asks for your BITS ID +
# password once (password goes to the macOS Keychain only), loads the launchd agent,
# then does a test login.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
HOME_DIR="$HOME/Library/Application Support/bits-autologin"
VENV="$HOME_DIR/venv"
PY="$VENV/bin/python"

echo "== bits-autologin installer =="

BASE=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
    BASE="$c"; break
  fi
done
if [ -z "$BASE" ]; then
  echo "Python 3.9+ not found. Install it (https://www.python.org/downloads/ or 'brew install python') and re-run."
  exit 1
fi

mkdir -p "$HOME_DIR"
[ -x "$PY" ] || { echo "Creating virtual environment ..."; "$BASE" -m venv "$VENV"; }
echo "Installing dependencies ..."
"$PY" -m pip install --quiet --disable-pip-version-check --upgrade "$REPO"

"$PY" -m bits_autologin setup
"$PY" -m bits_autologin install

echo "Testing login ..."
if "$PY" -m bits_autologin once --test; then
  echo "Done. It now runs in the background; nothing else to do."
else
  echo "Test login failed. Check: \"$PY\" -m bits_autologin status"
fi
