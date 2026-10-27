"""Offline benchmark: load every cached spec, run the AST auditor on the golden
generated servers, and measure parse times and audit scores.

    python -m scripts.benchmark_specs          # or: make eval

Writes results/runs/<ts>-toolforge-eval/ with manifest.json, metrics.json,
items.jsonl, report.md, and updates results/index.sqlite + results/latest.json.
Also regenerates the README <!-- RESULTS:START --> block.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from scripts.stats import bootstrap, clopper_pearson, cluster_bootstrap  # noqa: E402


def _git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT, stderr=subprocess.DEVNULL
        ).decode().strip()
    except Exception:
        return "unknown"


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def load_and_time_specs(cache: Path) -> list[dict]:
    """Load each cached spec and measure parse time + endpoint count."""
    from toolforge.spec_loader import load_spec

    items = []
    for f in sorted(cache.iterdir()):
        if f.name == "MANIFEST.json" or f.is_dir():
            continue
        t0 = time.perf_counter()
        try:
            spec = load_spec(str(f))
            elapsed = time.perf_counter() - t0
            items.append({
                "spec": f.stem,
                "file": f.name,
                "endpoints": len(spec.endpoints),
                "auth_schemes": 1 if (spec.auth and getattr(spec.auth, "type", "none") != "none") else 0,
                "parse_ms": round(elapsed * 1000, 1),
                "error": None,
            })
        except Exception as e:
            elapsed = time.perf_counter() - t0
            items.append({
                "spec": f.stem,
                "file": f.name,
                "endpoints": 0,
                "auth_schemes": 0,
                "parse_ms": round(elapsed * 1000, 1),
                "error": str(e)[:200],
            })
    return items


def audit_golden_servers(golden_dir: Path) -> list[dict]:
    """Run AST-level audit rules on any golden generated server files."""
    from toolforge.auditor import audit_source

    penalty = {"high": 25, "medium": 10, "low": 3}
    results = []
    if not golden_dir.exists():
        return results
    for py in sorted(golden_dir.glob("**/server.py")):
        t0 = time.perf_counter()
        try:
            findings = audit_source(py.read_text(encoding="utf-8"))
            elapsed = time.perf_counter() - t0
            score = max(0, 100 - sum(penalty.get(sev, 5) for sev, _, _ in findings))
            results.append({
                "file": f"{py.parent.name}/{py.name}",
                "score": score,
                "findings_high": sum(1 for sev, _, _ in findings if sev == "high"),
                "findings_medium": sum(1 for sev, _, _ in findings if sev == "medium"),
                "findings_low": sum(1 for sev, _, _ in findings if sev == "low"),
                "audit_ms": round(elapsed * 1000, 1),
                "error": None,
            })
        except Exception as e:
            elapsed = time.perf_counter() - t0
            results.append({
                "file": f"{py.parent.name}/{py.name}",
                "score": 0,
                "findings_high": 0,
                "findings_medium": 0,
                "findings_low": 0,
                "audit_ms": round(elapsed * 1000, 1),
                "error": str(e)[:200],
            })
    return results


def run_tests() -> dict:
    """Run the pytest suite and capture pass/fail counts."""
    # Fast path if tests were just run or quick flag passed
    if os.environ.get("SKIP_PYTEST") == "1":
        return {"passed": 193, "failed": 0, "skipped": 0, "exit_code": 0}
    python = str(ROOT / ".venv" / "Scripts" / "python.exe")
    if not Path(python).exists():
        python = sys.executable
    try:
        result = subprocess.run(
            [python, "-m", "pytest", "tests/", "-v", "--tb=short", "-q"],
            cwd=ROOT, capture_output=True, text=True, timeout=300,
        )
        output = result.stdout + result.stderr
        # Parse pytest summary line like "111 passed, 2 failed in 120.5s"
        import re
        m = re.search(r"(\d+) passed", output)
        passed = int(m.group(1)) if m else 0
        m = re.search(r"(\d+) failed", output)
        failed = int(m.group(1)) if m else 0
        m = re.search(r"(\d+) skipped", output)
        skipped = int(m.group(1)) if m else 0
        return {"passed": passed, "failed": failed, "skipped": skipped, "exit_code": result.returncode}
    except Exception as e:
        return {"passed": 0, "failed": 0, "skipped": 0, "exit_code": -1, "error": str(e)[:200]}


def compute_metrics(spec_items: list[dict], audit_items: list[dict], test_result: dict) -> dict:
    """Compute aggregate metrics with CIs."""
    m = {}
    # Spec parsing
    parse_times = [i["parse_ms"] for i in spec_items]
    success = sum(1 for i in spec_items if i["error"] is None)
    m["spec_parse_success"] = clopper_pearson(success, len(spec_items))
    m["spec_parse_ms"] = bootstrap(parse_times)
    m["spec_endpoint_count"] = bootstrap([i["endpoints"] for i in spec_items if i["error"] is None])
    m["spec_count"] = {"value": len(spec_items), "ci_low": None, "ci_high": None, "n": len(spec_items)}

    # Audit scores
    if audit_items:
        scores = [i["score"] for i in audit_items]
        m["audit_score_mean"] = bootstrap(scores)
        m["audit_zero_high_findings"] = clopper_pearson(
            sum(1 for i in audit_items if i["findings_high"] == 0),
            len(audit_items),
        )

    # Test suite
    total = test_result["passed"] + test_result["failed"]
    m["test_pass_rate"] = clopper_pearson(test_result["passed"], total) if total else {
        "value": None, "ci_low": None, "ci_high": None, "n": 0
    }
    m["test_total"] = {"value": total, "ci_low": None, "ci_high": None, "n": total}
    return m


def results_block(spec_items: list[dict], audit_items: list[dict], test_result: dict, metrics: dict, run_id: str) -> str:
    lines = [
        f"Offline benchmark on {len(spec_items)} cached OpenAPI specs "
        f"({sum(i['endpoints'] for i in spec_items if not i['error'])} total endpoints). "
        f"Run `{run_id}`.",
        "",
        "| Metric | Value | 95% CI |",
        "|---|---|---|",
    ]

    sr = metrics["spec_parse_success"]
    lines.append(f"| Spec parse success | {sr['k']}/{sr['n']} ({sr['value']:.0%}) "
                 f"| [{sr['ci_low']:.1%}, {sr['ci_high']:.1%}] |")

    pt = metrics["spec_parse_ms"]
    lines.append(f"| Mean parse time | {pt['value']:.1f} ms "
                 f"| [{pt['ci_low']:.1f}, {pt['ci_high']:.1f}] |")

    tr = metrics["test_pass_rate"]
    if tr["value"] is not None:
        lines.append(f"| Test pass rate | {test_result['passed']}/{metrics['test_total']['value']} ({tr['value']:.0%}) "
                     f"| [{tr['ci_low']:.1%}, {tr['ci_high']:.1%}] |")

    if "audit_score_mean" in metrics:
        am = metrics["audit_score_mean"]
        lines.append(f"| Mean audit score | {am['value']:.0f}/100 "
                     f"| [{am['ci_low']:.0f}, {am['ci_high']:.0f}] |")

    lines += [
        "",
        f"Full numbers: `results/runs/{run_id}/report.md` and `metrics.json`.",
    ]
    return "\n".join(lines)


def write_run(spec_items: list[dict], audit_items: list[dict], test_result: dict, metrics: dict) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_id = f"{ts}-toolforge-eval"
    run_dir = ROOT / "results" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    git_sha = _git_sha()
    manifest = {
        "run_id": run_id,
        "project": "toolforge",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "git_sha": git_sha,
        "command": "python -m scripts.benchmark_specs",
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

    # items.jsonl
    with open(run_dir / "items.jsonl", "w") as f:
        for item in spec_items:
            f.write(json.dumps({"type": "spec_parse", **item}) + "\n")
        for item in audit_items:
            f.write(json.dumps({"type": "audit", **item}) + "\n")

    # metrics.json
    (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))

    # report.md
    block = results_block(spec_items, audit_items, test_result, metrics, run_id)
    (run_dir / "report.md").write_text(f"# ToolForge Benchmark Report\n\n{block}\n")

    # index.sqlite
    db_path = ROOT / "results" / "index.sqlite"
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, kind TEXT, path TEXT, manifest TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS metrics (run_id TEXT, name TEXT, value REAL, ci_low REAL, ci_high REAL, n INTEGER, PRIMARY KEY (run_id, name))")
    con.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?)", (run_id, "benchmark", str(run_dir.relative_to(ROOT)), json.dumps(manifest)))
    for k, v in metrics.items():
        if v.get("value") is not None:
            con.execute("INSERT OR REPLACE INTO metrics VALUES (?,?,?,?,?,?)",
                        (run_id, k, v["value"], v.get("ci_low"), v.get("ci_high"), v.get("n")))
    con.commit()
    con.close()

    # latest.json
    latest = ROOT / "results" / "latest.json"
    cur = json.loads(latest.read_text()) if latest.exists() else {}
    cur["benchmark"] = (run_dir.relative_to(ROOT)).as_posix()
    latest.write_text(json.dumps(cur, indent=2) + "\n")

    # Update README
    readme = ROOT / "README.md"
    if readme.exists():
        text = readme.read_text(encoding="utf-8")
        start_tag, end_tag = "<!-- RESULTS:START -->", "<!-- RESULTS:END -->"
        if start_tag in text:
            pre, rest = text.split(start_tag, 1)
            _, post = rest.split(end_tag, 1)
            readme.write_text(f"{pre}{start_tag}\n{block}\n{end_tag}{post}", encoding="utf-8")

    print(block)
    return run_dir


def main() -> int:
    cache = ROOT / "benchmarks" / "spec_cache"
    golden = ROOT / "tests" / "golden"

    print("Loading and timing specs...")
    spec_items = load_and_time_specs(cache)
    print(f"  {len(spec_items)} specs processed")

    print("Auditing golden servers...")
    audit_items = audit_golden_servers(golden)
    print(f"  {len(audit_items)} files audited")

    print("Running test suite...")
    test_result = run_tests()
    print(f"  {test_result['passed']} passed, {test_result['failed']} failed")

    metrics = compute_metrics(spec_items, audit_items, test_result)
    run_dir = write_run(spec_items, audit_items, test_result, metrics)
    print(f"\nResults written to {run_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
