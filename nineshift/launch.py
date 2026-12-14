"""Start the local 9Shift server and open the app.

The distribution launcher runs ``python -m nineshift.launch`` from the
unzipped folder: the API serves the built UI, so one process and one browser
tab are all the app needs.
"""

from __future__ import annotations

import threading
import time
import urllib.request
import webbrowser

import uvicorn

__all__ = ["main"]

HOST = "127.0.0.1"
PORT = 8000
URL = f"http://{HOST}:{PORT}/"


def _open_when_ready() -> None:
    """Open the app only once the server answers (opening early shows a
    404/connection error until the user refreshes)."""
    health = f"{URL}api/health"
    for _ in range(120):  # up to ~60 s, normally a second or two
        try:
            with urllib.request.urlopen(health, timeout=1) as response:
                if response.status == 200:
                    break
        except OSError:
            time.sleep(0.5)
    webbrowser.open(URL)


def main() -> None:
    threading.Thread(target=_open_when_ready, daemon=True).start()
    uvicorn.run("nineshift.api.main:app", host=HOST, port=PORT)


if __name__ == "__main__":
    main()
