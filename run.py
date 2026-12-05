"""Start citewise and open the Evidence Desk in the browser.

    python run.py                 # http://127.0.0.1:8000 (next free port if busy)
    python run.py --port 8010 --no-browser
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser


def free_port(start: int) -> int:
    for p in range(start, start + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    return start


def open_when_ready(url: str, timeout: float = 180.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(url + "/api/status", timeout=2) as r:
                if r.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:  # noqa: BLE001 - still starting (models are loading)
            time.sleep(1.0)
    print(f"citewise is taking long to start; open {url} yourself.")


def main():
    ap = argparse.ArgumentParser(description="Run the citewise server")
    ap.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    port = free_port(a.port)
    url = f"http://{a.host}:{port}"
    print(f"citewise: starting on {url} (loading the search models takes a few seconds)...")
    if not a.no_browser:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    import uvicorn
    uvicorn.run("app.main:app", host=a.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
