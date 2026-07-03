@echo off
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONPATH=%~dp0.venv\Lib\site-packages;%~dp0"
set "PYTHONIOENCODING=utf-8"
"C:\Users\user\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -B -m uvicorn api.main:app --host 127.0.0.1 --port 8002 --no-access-log --log-level warning >> "%~dp0backend_8002_cmd.log" 2>&1
