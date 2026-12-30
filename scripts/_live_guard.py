"""Run a generated server so that it can only make a few slow GET requests.

usage: python -I _live_guard.py <log.jsonl> <max requests> server.py

Wraps httpx's transport inside the server's own process: any method but GET is refused, requests
start at least one second apart, and nothing is sent after the limit. Every request is logged.
"""

import json
import os
import runpy
import sys
import time

import httpx

LOG, LIMIT, SERVER = sys.argv[1], int(sys.argv[2]), sys.argv[3]
_real = httpx.HTTPTransport.handle_request
_state = {"sent": 0, "last": 0.0}


def _guarded(self, request):
    if request.method != "GET":
        raise PermissionError(f"live guard: {request.method} is never sent")
    if _state["sent"] >= LIMIT:
        raise PermissionError("live guard: request limit reached")
    time.sleep(max(0.0, _state["last"] + 1.05 - time.monotonic()))
    _state["sent"] += 1
    _state["last"] = time.monotonic()
    entry = {"url": str(request.url)}
    try:
        response = _real(self, request)
        entry.update(status=response.status_code, content_type=response.headers.get("content-type", ""),
                     location=response.headers.get("location", ""))
        return response
    except Exception as exc:
        entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
        raise
    finally:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


httpx.HTTPTransport.handle_request = _guarded
os.environ.setdefault("LIVE_GUARD", "1")
sys.argv = [SERVER]
runpy.run_path(SERVER, run_name="__main__")
