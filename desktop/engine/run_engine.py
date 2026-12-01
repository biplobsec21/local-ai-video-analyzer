"""Entry point of the bundled Footage Analyzer engine.

PyInstaller turns this file (plus the `app` package from ai_preparation) into one executable.
The desktop app starts it with its settings in environment variables (PORT, ANALYZER_DATA_DIR, …).
"""

import os
import threading
import time

import uvicorn

from app.main import app


def exit_with_parent(pid: int) -> None:
    """Quit when the desktop app is gone (even if it crashed), so no engine is left holding the port
    and the library database."""
    while True:
        time.sleep(2)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            os._exit(0)
        except PermissionError:
            pass  # still running


def main() -> None:
    parent = int(os.environ.get("FOOTAGE_PARENT_PID", "0"))
    if parent > 1:
        threading.Thread(target=exit_with_parent, args=(parent,), daemon=True).start()
    port = int(os.environ.get("PORT", "8765"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
