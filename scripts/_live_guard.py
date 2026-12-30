"""Run a generated server so that it can only make a few slow GET requests.

usage: python -I _live_guard.py server.py <log.jsonl> <max requests>

Wraps httpx's transport inside the server's own process: any method but GET is refused, requests
start at least one second apart, and nothing is sent after the limit. Every request is logged.
"""

import json
import os
import re
import runpy
import sys
import time

import httpx

SERVER, LOG, LIMIT = sys.argv[1], sys.argv[2], int(sys.argv[3])
_real = httpx.HTTPTransport.handle_request
_iter_bytes = httpx.Response.iter_bytes
_state = {"sent": 0, "last": 0.0}


def _log(entry):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def _bytes(self, chunk_size=None):
    """Log how the body starts: MCP splits lists into blocks, so the tool's text can't show it."""
    first = True
    for chunk in _iter_bytes(self, chunk_size):
        if first:
            _log({"body_start": chunk[:300].decode("utf-8", "replace")})
            first = False
        yield chunk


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
        _log(entry)


httpx.Response.iter_bytes = _bytes
httpx.HTTPTransport.handle_request = _guarded
# One request per call: switch the server's own retries off.
for name in re.findall(r"[A-Z0-9_]+_MAX_RETRIES", open(SERVER, encoding="utf-8").read()):
    os.environ[name] = "0"
sys.argv = [SERVER]
runpy.run_path(SERVER, run_name="__main__")
