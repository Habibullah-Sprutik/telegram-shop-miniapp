#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "==> 1. Собираем быстрый продакшен-бандл фронтенда..."
cd "${ROOT_DIR}/frontend"
npm run build

echo "==> 2. Запускаем единый сервер OREXA (API + Mini App + Админка + Бот) на http://127.0.0.1:8000 ..."
cd "${ROOT_DIR}/backend"
PYTHONPATH=. .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 &
SERVER_PID=$!

echo "==> 3. Поднимаем самовосстанавливающийся HTTPS-мост для Telegram Mini App..."
PYTHONPATH=. .venv/bin/python dev_tunnel.py &
TUNNEL_PID=$!

trap 'kill ${SERVER_PID} ${TUNNEL_PID} 2>/dev/null || true' EXIT INT TERM
wait
