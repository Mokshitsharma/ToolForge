"""Call every read-only tool of generated servers against the real API, with fixed arguments.

    python -m scripts.live_check <servers dir> <results file> [api ...]

No LLM: arguments and expected answers come from benchmarks/live_coverage/cases.json. A tool
passes if the API answers without an error and every expected pattern is in the answer. Tools
not marked read-only are never called and are listed as such.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from toolforge import mcp_client  # noqa: E402

CASES = ROOT / "benchmarks" / "live_coverage" / "cases.json"
PAUSE_S = 1.2


def resolve(value: Any, answers: dict[str, str]) -> Any:
    if not isinstance(value, dict) or not ({"$from", "$http"} & set(value)):
        return value
    if "$http" in value:
        text = httpx.get(value["$http"], timeout=30, headers={"User-Agent": "toolforge-live-check"}).text
    else:
        text = answers.get(value["$from"], "")
    match = re.search(value["regex"], text)
    if not match:
        raise LookupError(f"no value for {value['regex']} from {value.get('$from') or value['$http']}")
    return int(match[1]) if value["type"] == "int" else match[1]


async def check_server(server: Path, cases: dict[str, Any]) -> list[dict[str, Any]]:
    plan = json.loads((server.parent / "toolplan.json").read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    answers: dict[str, str] = {}
    try:
        async with mcp_client.connect(str(server)) as session:
            tools = {t["name"]: t for t in await mcp_client.list_tools(session)}
            for name in [t["name"] for t in plan["tools"]]:
                if not tools[name]["annotations"].get("readOnlyHint"):
                    rows.append({"tool": name, "status": "not called (write tool)"})
                    continue
                case = cases[name]
                row: dict[str, Any] = {"tool": name}
                try:
                    row["args"] = {k: resolve(v, answers) for k, v in case["args"].items()}
                    await asyncio.sleep(PAUSE_S)
                    start = time.perf_counter()
                    ok, text = await mcp_client.call_tool(session, name, row["args"])
                    answers[name] = text
                    missing = [p for p in case["expect"] if not re.search(p, text)]
                    row.update(status="pass" if ok and not missing else "fail", missing=missing,
                               seconds=round(time.perf_counter() - start, 2), chars=len(text), answer=text[:300])
                except Exception as exc:
                    row.update(status="fail", answer=f"{type(exc).__name__}: {exc}"[:300])
                rows.append(row)
    except Exception as exc:  # the server never started, so none of its tools can work
        done = {r["tool"] for r in rows}
        rows += [{"tool": n, "status": "fail", "answer": f"server did not start: {type(exc).__name__}"} for n in cases if n not in done]
        rows += [{"tool": t["name"], "status": "not called (write tool)"} for t in plan["tools"] if t["name"] not in {*done, *cases}]
    return rows


def main(argv: list[str]) -> int:
    servers, out, wanted = Path(argv[0]), Path(argv[1]), argv[2:]
    apis = json.loads(CASES.read_text(encoding="utf-8"))["apis"]
    result: dict[str, Any] = {"run_at": datetime.now(UTC).isoformat(timespec="seconds"), "servers": servers.as_posix(), "apis": {}}
    for api, entry in apis.items():
        if wanted and api not in wanted:
            continue
        rows = asyncio.run(check_server((servers / api / "server.py").resolve(), entry["cases"]))
        result["apis"][api] = rows
        called = [r for r in rows if r["status"] in ("pass", "fail")]
        print(f"{api}: {sum(r['status'] == 'pass' for r in called)}/{len(called)} read-only tools passed")
        for r in called:
            if r["status"] == "fail":
                print(f"   {r['tool']}: missing {r.get('missing')} | {r.get('answer', '')[:200]}")
        out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
