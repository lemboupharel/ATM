#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

# Auto-bootstrap on first run: zero manual setup required
if [ ! -x ".venv/bin/python" ]; then
  echo "==> Première exécution : création de l'environnement Python..."
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi

mkdir -p data
chmod +x scripts/atm-run 2>/dev/null || true

HOST="${ATM_HOST:-127.0.0.1}"
PORT="${ATM_PORT:-5000}"
echo "==> ATM – AT Monitor prêt sur http://${HOST}:${PORT}"
exec .venv/bin/python -m atm.app
