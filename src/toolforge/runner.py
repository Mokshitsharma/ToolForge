"""Drive a forge run: stream steps, pause for review, time each step, and write the
scorecard and trace. Shared by the CLI and the web UI."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from langgraph.types import Command

from .scorecard import write_scorecard
from .spec_loader import has_address

Event = dict[str, Any]


def describe(node: str, update: dict[str, Any]) -> str:
    """One human-readable line per finished step."""
    if node == "read_spec":
        return f"{len(update['api']['endpoints'])} endpoints in {update['api']['title']!r}"
    if node == "address":
        return update["api"]["base_url"] if has_address(update["api"]["base_url"]) else "no API address given"
    if node == "design":
        if update.get("plan") is None:
            return f"invalid output (attempt {update['attempts']})"
        return f"{len(update['plan']['tools'])} tools (attempt {update['attempts']})"
    if node == "check_plan":
        errs = update.get("feedback", [])
        return "plan is valid" if not errs else f"{len(errs)} problems, sending back to designer"
    if node == "review":
        return update.get("decision", "")
    if node == "generate":
        return ", ".join(update["files"])
    if node == "validate":
        r = update["report"]
        return f"{len(r['tools_found'])} tools load over MCP" if r["ok"] else "FAILED: " + "; ".join(r["errors"])
    if node == "test":
        t = update["test_report"]
        if t.get("error"):
            return f"tester stopped early: {t['error']}"
        msg =f"{len(t['passed'])} passed, {len(t['failed'])} failed, {len(t['skipped'])} write tools skipped"
        if update.get("redesign"):
            msg += f"; {len(t['design_issues'])} design issues, redesigning"
        return msg
    if node == "audit":
        a = update["audit"]
        return f"security score {a['score']}/100, {len(a['findings'])} findings"
    if node == "give_up":
        return "designer could not produce a valid plan"
    return ""


def run_forge(
    graph: Any,
    inputs: dict[str, Any],
    review: Callable[[dict[str, Any]], dict[str, str]],
    emit: Callable[[Event], None],
    ask_address: Callable[[dict[str, Any]], str] | None = None,
) -> dict[str, Any]:
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    payload: Any = inputs
    timings: dict[str, float] = {}
    trace: list[Event] = []
    last = time.perf_counter()

    def send(event: Event) -> None:
        trace.append({k: v for k, v in event.items() if k != "update"})
        emit(event)

    while True:
        interrupted = None
        for chunk in graph.stream(payload, config, stream_mode="updates"):
            for node, update in chunk.items():
                if node == "__interrupt__":
                    interrupted = update[0].value
                    continue
                now = time.perf_counter()
                timings[node] = timings.get(node, 0.0) + now - last
                send(
                    {
                        "type": "step",
                        "node": node,
                        "summary": describe(node, update or {}),
                        "seconds": round(now - last, 2),
                        "update": update or {},
                    }
                )
                last = now
        if interrupted is None:
            break
        if interrupted.get("ask") == "address":
            send({"type": "address", **{k: interrupted[k] for k in ("api_title", "path", "error")}})
            decision = {"base_url": ask_address(interrupted) if ask_address else ""}
        else:
            send({"type": "review", "plan": interrupted["plan"]})
            decision = review(interrupted["plan"])
        last = time.perf_counter()  # time spent waiting on a human isn't pipeline time
        payload = Command(resume=decision)

    state = graph.get_state(config).values
    card = None
    if state.get("files"):
        out = Path(state["files"][0]).parent
        card = write_scorecard(out, state, timings)
        with open(out / "trace.jsonl", "w", encoding="utf-8") as f:
            for event in trace:
                f.write(json.dumps(event, default=str) + "\n")
    emit({"type": "done", "status": state.get("status"), "scorecard": card})
    return state
