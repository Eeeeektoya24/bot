#!/usr/bin/env bash
set -euo pipefail

if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "[!] Создан файл .env — впиши BOT_TOKEN от @BotFather и запусти скрипт снова."
  exit 1
fi

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

source .venv/bin/activate
pip install --no-cache-dir -q -r requirements.txt
exec python main.py
