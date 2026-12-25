#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
APP_PORT="${PORT:-8765}"
echo "Menjalankan WSL Local Home di http://localhost:${APP_PORT}/ ..."
echo "Explainer Video Generator: http://localhost:${APP_PORT}/explainer"
exec .venv/bin/python app/server.py
