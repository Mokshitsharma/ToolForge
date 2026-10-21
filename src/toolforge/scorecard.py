"""Build the scorecard a finished run leaves next to the server: scorecard.json for
machines (CI, dashboards) and SCORECARD.md for people."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import AuditReport, TestReport


def build_scorecard(state: dict[str, Any], timings: dict[str, float]) -> dict[str, Any]:
    test = TestReport.model_validate(state["test_report"]) if state.get("test_report") else None
    audit = AuditReport.model_validate(state["audit"]) if state.get("audit") else None
    plan = state.get("plan") or {}
    tested = (len(test.passed) + len(test.failed)) if test else 0
    return {
        "server": plan.get("server_name"),
        "api": (state.get("api") or {}).get("title"),
        "status": state.get("status"),
        "tools": len(plan.get("tools", [])),
        "design_attempts": state.get("total_attempts", state.get("attempts")),
        "test_rounds": state.get("test_rounds", 0),
        "tests": None
        if test is None
        else {
            "pass_rate": round(len(test.passed) / tested, 3) if tested else None,
            "passed": test.passed,
            "failed": test.failed,
            "skipped_writes": test.skipped,
            "calls": len(test.calls),
            "median_call_ms": sorted(c.ms for c in test.calls)[len(test.calls) // 2]
            if test.calls
            else None,
            "open_design_issues": test.design_issues,
            "tester_error": test.error or None,
            "call_log": [
                {"tool": c.tool, "ok": c.ok, "ms": c.ms, "arguments": c.arguments, "output": c.output[:300]}
                for c in test.calls
            ],
        },
        "security": None
        if audit is None
        else {
            "score": audit.score,
            "high": sum(f.severity == "high" for f in audit.findings),
            "medium": sum(f.severity == "medium" for f in audit.findings),
            "low": sum(f.severity == "low" for f in audit.findings),
        },
        "seconds_per_step": {k: round(v, 2) for k, v in timings.items()},
    }


def render_markdown(card: dict[str, Any], audit: dict[str, Any] | None) -> str:
    lines = [f"# Scorecard: {card['server']}", "", f"API: **{card['api']}** · status: **{card['status']}**", ""]
    lines += ["| Metric | Value |", "|---|---|"]
    lines.append(f"| Tools | {card['tools']} |")
    lines.append(f"| Design attempts | {card['design_attempts']} |")
    lines.append(f"| Test rounds | {card['test_rounds']} |")
    t = card["tests"]
    if t:
        rate = "n/a" if t["pass_rate"] is None else f"{t['pass_rate']:.0%}"
        lines.append(f"| Live test pass rate | {rate} ({len(t['passed'])} passed, {len(t['failed'])} failed) |")
        lines.append(f"| Write tools not tested | {len(t['skipped_writes'])} |")
        lines.append(f"| Tool calls made | {t['calls']} (median {t['median_call_ms']} ms) |")
        if t["tester_error"]:
            lines.append(f"| Tester stopped early | {t['tester_error']} |")
    s = card["security"]
    if s:
        lines.append(f"| Security score | {s['score']}/100 ({s['high']} high, {s['medium']} medium, {s['low']} low) |")
    if t and t["open_design_issues"]:
        lines += ["", "## Open design issues", ""] + [f"- {i}" for i in t["open_design_issues"]]
    if audit and audit.get("findings"):
        lines += ["", "## Security findings", "", "| Severity | Check | Tool | Detail |", "|---|---|---|---|"]
        for f in audit["findings"]:
            lines.append(f"| {f['severity']} | {f['check']} | {f['tool'] or '-'} | {f['detail']} |")
    return "\n".join(lines) + "\n"


def write_scorecard(out_dir: Path, state: dict[str, Any], timings: dict[str, float]) -> dict[str, Any]:
    card = build_scorecard(state, timings)
    (out_dir / "scorecard.json").write_text(json.dumps(card, indent=2), encoding="utf-8")
    (out_dir / "SCORECARD.md").write_text(render_markdown(card, state.get("audit")), encoding="utf-8")
    return card
