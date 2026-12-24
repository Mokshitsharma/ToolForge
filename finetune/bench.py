"""Response time and throughput of a running OpenAI-compatible server (standard library only).

    python -m finetune.bench --model finetune/out/merged --requests 100

Sends validation prompts (never the test set) at 1, 4 and 8 parallel requests, after a warm-up.
Every request in a level uses a different prompt, and levels don't share prompts, so prefix
caching can't flatter the numbers.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))]


def summary(seconds: list[float], tokens: list[int], wall: float) -> dict[str, Any]:
    return {
        "requests": len(seconds),
        "p50_ms": round(1000 * statistics.median(seconds)),
        "p95_ms": round(1000 * percentile(seconds, 0.95)),
        "requests_per_second": round(len(seconds) / wall, 2),
        "output_tokens_per_second": round(sum(tokens) / wall, 1),
        "mean_output_tokens": round(statistics.mean(tokens), 1),
    }


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument("--model", required=True)
    p.add_argument("--url", default="http://127.0.0.1:1053/v1")
    p.add_argument("--requests", type=int, default=100)
    p.add_argument("--data", type=Path, default=HERE / "data" / "val.jsonl")
    a = p.parse_args()
    rows = [json.loads(line) for line in a.data.read_text(encoding="utf-8").splitlines()]
    # First replies only: servers want ids on earlier tool calls, which the training rows don't have.
    rows = [r for r in rows if r["kind"] == "call" and len(json.loads(r["messages"])) == 2]
    levels = (1, 4, 8)
    if len(rows) < a.requests * len(levels) + 8:
        p.error(f"only {len(rows)} prompts; lower --requests")

    def ask(row: dict[str, Any]) -> tuple[float, int]:
        body = {
            "model": a.model, "messages": json.loads(row["messages"])[:-1], "tools": json.loads(row["tools"]),
            "temperature": 0, "max_tokens": 512, "chat_template_kwargs": {"enable_thinking": False},
        }  # fmt: skip
        headers = {"Content-Type": "application/json"}
        request = urllib.request.Request(a.url + "/chat/completions", json.dumps(body).encode(), headers)
        began = time.perf_counter()
        with urllib.request.urlopen(request, timeout=300) as response:
            usage = json.load(response)["usage"]
        return time.perf_counter() - began, usage["completion_tokens"]

    for row in rows[:8]:
        ask(row)
    report: dict[str, Any] = {"model": a.model}
    for i, parallel in enumerate(levels):
        batch = rows[8 + i * a.requests : 8 + (i + 1) * a.requests]
        began = time.perf_counter()
        with ThreadPoolExecutor(parallel) as pool:
            answers = list(pool.map(ask, batch))
        wall = time.perf_counter() - began
        report[f"parallel_{parallel}"] = summary([s for s, _ in answers], [t for _, t in answers], wall)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
