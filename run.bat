@echo off
chcp 65001 >nul
if not exist ".env" (
  copy .env.example .env >nul
  echo [!] Создан файл .env — открой его, впиши BOT_TOKEN от @BotFather и запусти снова.
  pause
  exit /b 1
)
if not exist ".venv" (
  python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install --no-cache-dir -q -r requirements.txt
python main.py
pause
