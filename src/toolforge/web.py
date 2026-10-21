"""Web UI: start a build, watch each agent step live (server-sent events), approve the
tool plan with a click, and download the result.

Meant for local use. A build downloads arbitrary URLs and runs generated code, so don't
expose this on a public address without authentication in front of it.
"""

from __future__ import annotations

import asyncio
import json
import queue
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from .cli import pick_designer, pick_tester
from .designer import make_designer
from .graph import build_graph
from .runner import run_forge
from .tester import make_tester

STATIC = Path(__file__).parent / "static"
OUTPUT_ROOT = Path("generated") / "web"
DOWNLOADABLE = {"server.py", "README.md", "SCORECARD.md", "scorecard.json", "toolplan.json", "trace.jsonl"}
REVIEW_TIMEOUT_S = 3600


class Run:
    def __init__(self) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.events: list[dict[str, Any]] = []
        self.decisions: queue.Queue[dict[str, str]] = queue.Queue()
        self.out_dir = OUTPUT_ROOT / self.id
        self.done = False

    def emit(self, event: dict[str, Any]) -> None:
        self.events.append(_public(event))

    def review(self, plan: dict[str, Any]) -> dict[str, str]:
        try:
            return self.decisions.get(timeout=REVIEW_TIMEOUT_S)
        except queue.Empty:
            return {"action": "reject"}


RUNS: dict[str, Run] = {}


def _public(event: dict[str, Any]) -> dict[str, Any]:
    """Strip the raw state update; attach a small, UI-sized detail instead."""
    out = {k: v for k, v in event.items() if k != "update"}
    update = event.get("update") or {}
    if event.get("node") == "design" and update.get("plan"):
        out["detail"] = [t["name"] for t in update["plan"]["tools"]]
    elif event.get("node") == "check_plan":
        out["detail"] = update.get("feedback", [])
    elif event.get("node") == "test":
        t = update["test_report"]
        out["detail"] = {k: t[k] for k in ("passed", "failed", "skipped", "design_issues")}
    elif event.get("node") == "audit":
        out["detail"] = update["audit"]["findings"]
    return out


def _worker(run: Run, inputs: dict[str, Any], designer: str, tester: str) -> None:
    try:
        graph = build_graph(make_designer(designer), make_tester(tester))
        run_forge(graph, inputs, review=run.review, emit=run.emit)
    except Exception as exc:  # surface any failure to the UI instead of dying silently
        run.emit({"type": "error", "message": f"{exc.__class__.__name__}: {exc}"})
    finally:
        run.done = True


async def index(request: Request) -> HTMLResponse:
    return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))


async def start_run(request: Request) -> JSONResponse:
    body = await request.json()
    run = Run()
    run.out_dir.mkdir(parents=True, exist_ok=True)

    source = (body.get("source") or "").strip()
    spec_text = body.get("spec_text") or ""
    if spec_text.strip():
        suffix = ".json" if spec_text.lstrip().startswith("{") else ".yaml"
        path = Path(tempfile.mkdtemp()) / f"spec{suffix}"
        path.write_text(spec_text, encoding="utf-8")
        source = str(path)
    if not source:
        return JSONResponse({"error": "give a spec URL or paste a spec"}, status_code=400)

    designer = pick_designer(body.get("designer") or "auto")
    tester = pick_tester(body.get("tester") or "auto")
    inputs = {
        "source": source,
        "out_dir": str(run.out_dir),
        "max_tools": int(body.get("max_tools") or 12),
        "allow_writes": bool(body.get("allow_writes")),
        "auto_approve": False,
        "max_test_rounds": 2,
    }
    RUNS[run.id] = run
    run.emit({"type": "start", "designer": designer, "tester": tester, "source": source})
    threading.Thread(target=_worker, args=(run, inputs, designer, tester), daemon=True).start()
    return JSONResponse({"run_id": run.id})


async def events(request: Request) -> StreamingResponse | JSONResponse:
    run = RUNS.get(request.path_params["run_id"])
    if run is None:
        return JSONResponse({"error": "unknown run"}, status_code=404)

    async def stream():
        sent = 0
        while True:
            while sent < len(run.events):
                yield f"data: {json.dumps(run.events[sent], default=str)}\n\n"
                sent += 1
            if run.done and sent >= len(run.events):
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(0.25)

    return StreamingResponse(stream(), media_type="text/event-stream")


async def submit_review(request: Request) -> JSONResponse:
    run = RUNS.get(request.path_params["run_id"])
    if run is None:
        return JSONResponse({"error": "unknown run"}, status_code=404)
    body = await request.json()
    action = body.get("action")
    if action not in {"approve", "revise", "reject"}:
        return JSONResponse({"error": "action must be approve, revise or reject"}, status_code=400)
    run.decisions.put({"action": action, "feedback": str(body.get("feedback") or "")})
    return JSONResponse({"ok": True})


async def download(request: Request) -> FileResponse | JSONResponse:
    run = RUNS.get(request.path_params["run_id"])
    name = request.path_params["name"]
    if run is None or name not in DOWNLOADABLE or not (run.out_dir / name).exists():
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(run.out_dir / name, filename=name)


app = Starlette(
    routes=[
        Route("/", index),
        Route("/api/runs", start_run, methods=["POST"]),
        Route("/api/runs/{run_id}/events", events),
        Route("/api/runs/{run_id}/review", submit_review, methods=["POST"]),
        Route("/api/runs/{run_id}/files/{name}", download),
    ]
)
