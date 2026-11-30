#!/usr/bin/env bash
# Запуск AI-компании на Mac без Docker: база SQLite в ./data, Mac не засыпает, пока система работает.
# Использование: bash run_local.sh   (остановка — Ctrl+C)
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "==> Создаю окружение Python"
  python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
fi
.venv/bin/pip install -q -r requirements.txt

set -a
. ./.env
set +a
export DATABASE_URL="sqlite+aiosqlite:///$(pwd)/data/company.db"
export WORKSPACE_DIR="$(pwd)/data/workspace"
export PROVIDERS_FILE="$(pwd)/data/providers.json"
mkdir -p data/workspace

echo "==> AI-компания запущена. Веб-панель: http://localhost:${WEB_PORT:-8080}  Остановить: Ctrl+C"
exec caffeinate -i .venv/bin/python -m app.main
