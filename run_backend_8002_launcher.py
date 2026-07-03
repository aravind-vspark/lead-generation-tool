import os
import sys
import traceback
from pathlib import Path


REPO = Path(r"C:\Users\user\OneDrive - vspark technologies\Lead-Generation-Tool-Vspark-main")
LOG = REPO / "backend_8002_launcher.log"


def log(message: str) -> None:
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(message + "\n")


try:
    os.chdir(REPO)
    sys.path.insert(0, str(REPO))
    sys.path.insert(0, str(REPO / ".venv" / "Lib" / "site-packages"))
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"

    log("Starting backend on 127.0.0.1:8002")
    import uvicorn

    uvicorn.run("api.main:app", host="127.0.0.1", port=8002, log_level="warning", access_log=False)
except Exception:
    log("Backend launcher failed:")
    log(traceback.format_exc())
    raise
