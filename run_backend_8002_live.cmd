@echo off
set "REPO=C:\Users\user\OneDrive - vspark technologies\Lead-Generation-Tool-Vspark-main"
set "PYTHON=C:\Users\user\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
set "PYTHONPATH=%REPO%\.venv\Lib\site-packages;%REPO%\venv\Lib\site-packages;%REPO%"
set "PYTHONIOENCODING=utf-8"
cd /d "%REPO%"
"%PYTHON%" -m uvicorn api.main:app --host 127.0.0.1 --port 8002 > backend_8002_live.out.log 2> backend_8002_live.err.log
