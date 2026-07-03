@echo off
set "REPO=C:\Users\user\OneDrive - vspark technologies\Lead-Generation-Tool-Vspark-main"
set "PYTHONW=C:\Users\user\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONPATH=%REPO%\.venv\Lib\site-packages;%REPO%"
set "PYTHONIOENCODING=utf-8"
cd /d "%REPO%"
start "backend8002" /min "%PYTHONW%" -B -m uvicorn api.main:app --host 127.0.0.1 --port 8002 --no-access-log --log-level warning
