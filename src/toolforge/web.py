"""Web UI and job API: builds run as async jobs on a bounded worker pool.

  POST /api/runs                  start a build -> 202 {run_id, status_url}
                                  429 + Retry-After when the user's quota is used up,
                                  503 + Retry-After when the job queue is full
  GET  /api/runs/{id}             job status (for polling)
  GET  /api/runs/{id}/events      the same progress as server-sent events
  POST /api/runs/{id}/review      approve / revise / reject the tool plan
  GET  /api/runs/{id}/files/{f}   download an output file
  GET  /healthz, /readyz          liveness / readiness
  GET  /metrics                   Prometheus text format

Meant for local use. A build downloads arbitrary URLs and runs generated code, so don't
expose this on a public address without authentication in front of it. Users are told
apart by the X-ToolForge-User header (set it from your auth proxy) or the client IP.
State is in memory, so run one instance (see docs/adr/0001-in-process-job-queue.md).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import queue
import tempfile
import threading
import time
import uuid
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    StreamingResponse,
)
from starlette.routing import Match, Route

from .cache import BuildCache, CachingDesigner
from .cli import pick_designer, pick_tester
from .designer import make_designer
from .graph import build_graph
from .runner import run_forge
from .spec_loader import SpecError, with_address
from .tester import make_tester

STATIC = Path(__file__).parent / "static"
OUTPUT_ROOT = Path("generated") / "web"
DOWNLOADABLE = {"server.py", "README.md", "SCORECARD.md", "scorecard.json", "toolplan.json", "trace.jsonl"}
REVIEW_TIMEOUT_S = 3600
WORKERS = int(os.environ.get("TOOLFORGE_WORKERS", "2"))
MAX_QUEUED = int(os.environ.get("TOOLFORGE_MAX_QUEUED", "8"))  # waiting + running jobs
USER_BUILDS_PER_HOUR = int(os.environ.get("TOOLFORGE_USER_BUILDS_PER_HOUR", "20"))
USER_MAX_ACTIVE = int(os.environ.get("TOOLFORGE_USER_MAX_ACTIVE", "2"))
MAX_SOURCE_CHARS = 2048
MAX_SPEC_TEXT_BYTES = 2 * 1024 * 1024
MAX_RUNS_KEPT = 200
DESIGNERS = {"auto", "groq", "gemini", "claude", "heuristic"}
TESTERS = {"auto", "groq", "heuristic", "none"}

log = logging.getLogger("toolforge.web")


def _json_log(**fields: Any) -> None:
    log.info(json.dumps(fields, default=str))


class Run:
    def __init__(self, user: str = "anonymous") -> None:
        self.id = uuid.uuid4().hex  # 128-bit: the run id is the only capability for a run
        self.user = user
        self.events: list[dict[str, Any]] = []
        self.decisions: queue.Queue[dict[str, str]] = queue.Queue()
        self.out_dir = OUTPUT_ROOT / self.id
        self.state = "queued"  # queued | running | awaiting_review | done | failed
        self.created = time.time()
        self.asking_address = False
        self.done = False

    def emit(self, event: dict[str, Any]) -> None:
        self.asking_address = event.get("type") == "address"
        if event.get("type") in ("review", "address"):
            self.state = "awaiting_review"
        elif event.get("type") == "step" and self.state == "awaiting_review":
            self.state = "running"
        self.events.append(_public(event))

    def review(self, plan: dict[str, Any]) -> dict[str, str]:
        try:
            return self.decisions.get(timeout=REVIEW_TIMEOUT_S)
        except queue.Empty:
            return {"action": "reject"}

    def ask_address(self, question: dict[str, Any]) -> str:
        decision = self.review({})
        if decision["action"] != "address":  # no answer in time, or shutting down: the review ends the run
            self.decisions.put(decision)
            return ""
        return decision["base_url"]

    def status(self) -> dict[str, Any]:
        done = next((e for e in self.events if e["type"] == "done"), None)
        return {
            "run_id": self.id,
            "state": self.state,
            "events": len(self.events),
            "last": self.events[-1] if self.events else None,
            "build_status": done.get("status") if done else None,
            "scorecard": done.get("scorecard") if done else None,
        }


RUNS: dict[str, Run] = {}


class Metrics:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: dict[tuple[str, str, int], int] = defaultdict(int)
        self.duration_sum: dict[str, float] = defaultdict(float)
        self.duration_count: dict[str, int] = defaultdict(int)
        self.jobs: dict[str, int] = defaultdict(int)

    def observe(self, route: str, method: str, status: int, seconds: float) -> None:
        with self.lock:
            self.requests[(route, method, status)] += 1
            self.duration_sum[route] += seconds
            self.duration_count[route] += 1


class Quotas:
    """Per-user sliding-window build quota plus a cap on concurrent jobs."""

    def __init__(self, per_hour: int, max_active: int) -> None:
        self.per_hour, self.max_active = per_hour, max_active
        self.starts: dict[str, deque[float]] = defaultdict(deque)
        self.active: dict[str, int] = defaultdict(int)
        self.lock = threading.Lock()

    def try_start(self, user: str) -> int:
        """0 if allowed, else seconds to wait before retrying."""
        now = time.time()
        with self.lock:
            window = self.starts[user]
            while window and window[0] <= now - 3600:
                window.popleft()
            if self.active[user] >= self.max_active:
                return 30
            if len(window) >= self.per_hour:
                return int(window[0] + 3600 - now) + 1 if window else 3600
            window.append(now)
            self.active[user] += 1
            return 0

    def finish(self, user: str) -> None:
        with self.lock:
            self.active[user] = max(0, self.active[user] - 1)


class JobManager:
    """Bounded worker pool + bounded admission + dead-letter list of failed jobs."""

    def __init__(self, workers: int, max_queued: int) -> None:
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="build")
        self.max_queued = max_queued
        self.pending = 0
        self.lock = threading.Lock()
        self.accepting = True
        self.dead_letter: deque[dict[str, Any]] = deque(maxlen=100)

    def submit(self, run: Run, fn: Any, *args: Any) -> bool:
        with self.lock:
            if not self.accepting or self.pending >= self.max_queued:
                return False
            self.pending += 1

        def job() -> None:
            try:
                fn(run, *args)
            finally:
                with self.lock:
                    self.pending -= 1

        self.pool.submit(job)
        return True

    def shutdown(self) -> None:
        """Graceful shutdown: stop admitting, drop queued jobs, unblock pending reviews."""
        with self.lock:
            self.accepting = False
        for run in list(RUNS.values()):
            if not run.done:
                run.decisions.put({"action": "reject"})
        self.pool.shutdown(wait=False, cancel_futures=True)


METRICS = Metrics()
QUOTAS = Quotas(USER_BUILDS_PER_HOUR, USER_MAX_ACTIVE)
JOBS = JobManager(WORKERS, MAX_QUEUED)
CACHE = BuildCache()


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
    run.state = "running"
    METRICS.jobs["started"] += 1
    try:
        cached = CachingDesigner(make_designer(designer), CACHE, run.user, designer)
        graph = build_graph(cached, make_tester(tester), spec_cache=CACHE.specs, user=run.user)
        run_forge(graph, inputs, review=run.review, emit=run.emit, ask_address=run.ask_address)
        run.state = "done"
    except Exception as exc:  # surface any failure to the UI instead of dying silently
        run.state = "failed"
        run.emit({"type": "error", "message": f"{exc.__class__.__name__}: {str(exc)[:500]}"})
        JOBS.dead_letter.append({"run_id": run.id, "error": exc.__class__.__name__, "at": time.time()})
    finally:
        METRICS.jobs[run.state] += 1
        QUOTAS.finish(run.user)
        run.done = True
        _json_log(event="job_finished", run_id=run.id, state=run.state)


def _user(request: Request) -> str:
    """Quota/cache key. The client IP by default; the X-Toolforge-User header is only
    trusted when an authenticating proxy sets it (TOOLFORGE_TRUST_USER_HEADER=1),
    otherwise anyone could dodge quotas by inventing user names."""
    ip = request.client.host if request.client else "unknown"
    if os.environ.get("TOOLFORGE_TRUST_USER_HEADER") == "1":
        user = (request.headers.get("x-toolforge-user") or "").strip()[:64]
        return user or ip
    return ip


def _evict_old_runs() -> None:
    finished = sorted((r for r in RUNS.values() if r.done), key=lambda r: r.created)
    for run in finished[: max(0, len(RUNS) - MAX_RUNS_KEPT)]:
        RUNS.pop(run.id, None)


def _bad(msg: str, status: int = 400, **headers: str) -> JSONResponse:
    return JSONResponse({"error": msg}, status_code=status, headers=headers or None)


async def index(request: Request) -> HTMLResponse:
    return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))


def _validate(body: Any) -> tuple[dict[str, Any] | None, str]:
    if not isinstance(body, dict):
        return None, "body must be a JSON object"
    source = str(body.get("source") or "").strip()
    spec_text = body.get("spec_text") or ""
    if not isinstance(spec_text, str) or len(spec_text.encode()) > MAX_SPEC_TEXT_BYTES:
        return None, f"spec_text must be a string under {MAX_SPEC_TEXT_BYTES} bytes"
    if len(source) > MAX_SOURCE_CHARS:
        return None, "source is too long"
    if not source and not spec_text.strip():
        return None, "give a spec URL or paste a spec"
    local = source and not source.startswith(("http://", "https://"))
    if local and not spec_text.strip() and not os.environ.get("TOOLFORGE_ALLOW_LOCAL_FILES"):
        return None, "source must be an http(s) URL (or paste the spec)"
    designer, tester = str(body.get("designer") or "auto"), str(body.get("tester") or "auto")
    if designer not in DESIGNERS or tester not in TESTERS:
        return None, "unknown designer or tester"
    try:
        max_tools = int(body.get("max_tools") or 12)
    except (TypeError, ValueError):
        return None, "max_tools must be an integer"
    if not 1 <= max_tools <= 50:
        return None, "max_tools must be between 1 and 50"
    base_url = str(body.get("base_url") or "").strip()
    if base_url:
        try:
            with_address("", base_url)
        except SpecError as exc:
            return None, str(exc)
    return {
        "source": source,
        "base_url": base_url,
        "spec_text": spec_text,
        "designer": designer,
        "tester": tester,
        "max_tools": max_tools,
        "allow_writes": bool(body.get("allow_writes")),
        "auto_approve": bool(body.get("auto_approve")),
    }, ""


async def start_run(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError:
        return _bad("body must be JSON")
    req, error = _validate(body)
    if req is None:
        return _bad(error)

    user = _user(request)
    wait = QUOTAS.try_start(user)
    if wait:
        return _bad("build quota used up; retry later", 429, **{"Retry-After": str(wait)})

    run = Run(user)
    run.out_dir.mkdir(parents=True, exist_ok=True)
    source = req["source"]
    if req["spec_text"].strip():
        suffix = ".json" if req["spec_text"].lstrip().startswith("{") else ".yaml"
        path = Path(tempfile.mkdtemp()) / f"spec{suffix}"
        path.write_text(req["spec_text"], encoding="utf-8")
        source = str(path)

    designer, tester = pick_designer(req["designer"]), pick_tester(req["tester"])
    inputs = {
        "source": source,
        "out_dir": str(run.out_dir),
        "base_url": req["base_url"],
        "max_tools": req["max_tools"],
        "allow_writes": req["allow_writes"],
        "auto_approve": req["auto_approve"],
        "max_test_rounds": 2,
    }
    _evict_old_runs()
    RUNS[run.id] = run
    run.emit({"type": "start", "designer": designer, "tester": tester})
    if not JOBS.submit(run, _worker, inputs, designer, tester):
        RUNS.pop(run.id, None)
        QUOTAS.finish(user)
        return _bad("server is busy; retry later", 503, **{"Retry-After": "30"})
    _json_log(event="job_queued", run_id=run.id, designer=designer, tester=tester)
    return JSONResponse({"run_id": run.id, "status_url": f"/api/runs/{run.id}"}, status_code=202)


async def run_status(request: Request) -> JSONResponse:
    run = RUNS.get(request.path_params["run_id"])
    if run is None:
        return _bad("unknown run", 404)
    return JSONResponse(run.status())


async def events(request: Request) -> StreamingResponse | JSONResponse:
    run = RUNS.get(request.path_params["run_id"])
    if run is None:
        return _bad("unknown run", 404)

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
        return _bad("unknown run", 404)
    try:
        body = await request.json()
    except ValueError:
        return _bad("body must be JSON")
    action = body.get("action") if isinstance(body, dict) else None
    if run.asking_address:
        if action != "address":
            return _bad("the run is waiting for the API address (action: address)", 409)
        run.asking_address = False
        run.decisions.put({"action": "address", "base_url": str(body.get("base_url") or "")[:MAX_SOURCE_CHARS]})
        return JSONResponse({"ok": True})
    if action not in {"approve", "revise", "reject"}:
        return _bad("action must be approve, revise or reject")
    run.decisions.put({"action": action, "feedback": str(body.get("feedback") or "")[:2000]})
    return JSONResponse({"ok": True})


async def download(request: Request) -> FileResponse | JSONResponse:
    run = RUNS.get(request.path_params["run_id"])
    name = request.path_params["name"]
    if run is None or name not in DOWNLOADABLE or not (run.out_dir / name).exists():
        return _bad("not found", 404)
    return FileResponse(run.out_dir / name, filename=name)


async def healthz(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


async def readyz(request: Request) -> JSONResponse:
    ready = JOBS.accepting and JOBS.pending < JOBS.max_queued
    return JSONResponse({"ready": ready, "pending": JOBS.pending}, status_code=200 if ready else 503)


async def metrics(request: Request) -> PlainTextResponse:
    lines = ["# TYPE toolforge_http_requests_total counter"]
    with METRICS.lock:
        for (route, method, status), n in sorted(METRICS.requests.items()):
            lines.append(
                f'toolforge_http_requests_total{{route="{route}",method="{method}",status="{status}"}} {n}'
            )
        lines.append("# TYPE toolforge_http_request_seconds summary")
        for route in sorted(METRICS.duration_count):
            lines.append(f'toolforge_http_request_seconds_sum{{route="{route}"}} {METRICS.duration_sum[route]:.6f}')
            lines.append(f'toolforge_http_request_seconds_count{{route="{route}"}} {METRICS.duration_count[route]}')
        for state, n in sorted(METRICS.jobs.items()):
            lines.append(f'toolforge_jobs_total{{state="{state}"}} {n}')
    lines.append(f"toolforge_jobs_pending {JOBS.pending}")
    lines.append(f"toolforge_dead_letter_jobs {len(JOBS.dead_letter)}")
    for name, cache in (("spec", CACHE.specs), ("plan", CACHE.plans)):
        lines.append(f'toolforge_cache_hits_total{{cache="{name}"}} {cache.hits}')
        lines.append(f'toolforge_cache_misses_total{{cache="{name}"}} {cache.misses}')
        lines.append(f'toolforge_cache_hit_ratio{{cache="{name}"}} {cache.hit_ratio:.4f}')
    return PlainTextResponse("\n".join(lines) + "\n")


class RequestContext(BaseHTTPMiddleware):
    """Request id, JSON access log, metrics, security headers."""

    async def dispatch(self, request: Request, call_next: Any) -> Any:
        rid = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex[:16]
        start = time.perf_counter()
        response = await call_next(request)
        seconds = time.perf_counter() - start
        route = next(
            (r.path for r in request.app.routes if r.matches(request.scope)[0] == Match.FULL),
            "other",
        )
        METRICS.observe(route, request.method, response.status_code, seconds)
        response.headers["X-Request-Id"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'"
        )
        _json_log(rid=rid, method=request.method, route=route, status=response.status_code,
                  ms=round(seconds * 1000, 1))
        return response


@contextlib.asynccontextmanager
async def lifespan(app: Starlette):
    yield
    JOBS.shutdown()


app = Starlette(
    routes=[
        Route("/", index),
        Route("/healthz", healthz),
        Route("/readyz", readyz),
        Route("/metrics", metrics),
        Route("/api/runs", start_run, methods=["POST"]),
        Route("/api/runs/{run_id}", run_status),
        Route("/api/runs/{run_id}/events", events),
        Route("/api/runs/{run_id}/review", submit_review, methods=["POST"]),
        Route("/api/runs/{run_id}/files/{name}", download),
    ],
    middleware=[Middleware(RequestContext)],
    lifespan=lifespan,
)
