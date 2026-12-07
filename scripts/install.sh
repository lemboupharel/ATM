#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo "==> Installing ATM – AT Monitor in $PROJECT_DIR"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required. Install it with: sudo apt install python3 python3-venv" >&2
  exit 1
fi

if ! command -v atq >/dev/null 2>&1; then
  echo "Warning: 'at' package not found. Install it on Ubuntu/Debian with: sudo apt install at && sudo systemctl enable --now atd"
fi

if [ ! -d ".venv" ]; then
  echo "==> Creating Python virtual environment (.venv)"
  python3 -m venv .venv
fi

echo "==> Installing Python dependencies"
.venv/bin/pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements.txt

mkdir -p data

if [ ! -f "config/config.py" ]; then
  echo "==> Creating config/config.py with generated local secrets"
  SECRET_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
  AGENT_TOKEN="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(24))')"
  cp config/config.example.py config/config.py
  sed -i "s/change-me-in-production/${SECRET_KEY}/g" config/config.py
  sed -i "s/change-me-agent-token/${AGENT_TOKEN}/g" config/config.py
  chmod 600 config/config.py
  echo "    Generated config/config.py (chmod 600)."
else
  echo "==> Keeping existing config/config.py"
fi

chmod +x scripts/start.sh scripts/atm-run

echo "==> Installation complete!"
echo "    Start ATM with: ./scripts/start.sh"
