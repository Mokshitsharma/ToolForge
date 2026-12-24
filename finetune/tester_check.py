"""Run ToolForge's tester agent with a local model on the ten live-API servers.

    TOOLFORGE_LOCAL_URL=... python -m finetune.tester_check sft --model finetune/out/merged --out sft.json

Read-only tools only. Whether a call worked comes from the recorded call, not from the model.
Public APIs vary from hour to hour, so compare models from runs made close together.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument("label")
    p.add_argument("--model", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--servers", type=Path, default=ROOT / "benchmarks" / "live_coverage" / "second_build")
    a = p.parse_args()

    from toolforge.tester import LocalTester

    apis: dict[str, Any] = {}
    for server in sorted(a.servers.glob("*/server.py")):
        plan = json.loads((server.parent / "toolplan.json").read_text(encoding="utf-8"))
        began = time.time()
        try:
            report = LocalTester(a.model).test(str(server), allow_writes=False)
        except Exception as exc:  # one broken server must not hide the others
            apis[server.parent.name] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            continue
        apis[server.parent.name] = {
            "read_only_tools": len(plan["tools"]) - len(report.skipped),
            "called": len({c.tool for c in report.calls}),
            "passed": len(report.passed),
            "calls": len(report.calls),
            "calls_ok": sum(c.ok for c in report.calls),
            "seconds": round(time.time() - began, 1),
            "log": [{"tool": c.tool, "arguments": c.arguments, "ok": c.ok, "output": c.output[:200]} for c in report.calls],
        }
        print(server.parent.name, {k: v for k, v in apis[server.parent.name].items() if k != "log"}, flush=True)
    keys = ("read_only_tools", "called", "passed", "calls", "calls_ok")
    total = {k: sum(v.get(k, 0) for v in apis.values()) for k in keys}
    total["servers_failed"] = sum("error" in v for v in apis.values())
    a.out.write_text(json.dumps({"label": a.label, "model": a.model, "total": total, "apis": apis}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(total))


if __name__ == "__main__":
    main()
