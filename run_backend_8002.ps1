$repo = "C:\Users\user\OneDrive - vspark technologies\Lead-Generation-Tool-Vspark-main"
$python = "C:\Users\user\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"

$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONPATH = "$repo\.venv\Lib\site-packages;$repo"
$env:PYTHONIOENCODING = "utf-8"

Set-Location $repo
& $python -B -m uvicorn api.main:app --host 127.0.0.1 --port 8002 --no-access-log --log-level warning
