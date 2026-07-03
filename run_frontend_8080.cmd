@echo off
set "REPO=C:\Users\user\OneDrive - vspark technologies\Lead-Generation-Tool-Vspark-main"
set "PYTHON=C:\Users\user\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
cd /d "%REPO%"
"%PYTHON%" -m http.server 8080 --bind 127.0.0.1 --directory frontend > frontend_8080.out.log 2> frontend_8080.err.log
