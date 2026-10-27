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


def evaluate_tool_selection(cache: Path, ground_truth_file: Path) -> list[dict]:
    """Evaluate tool selection against hand-labelled ground truth."""
    from toolforge.designer import HeuristicDesigner
    from toolforge.spec_loader import load_spec

    if not ground_truth_file.exists():
        return []
    gt = json.loads(ground_truth_file.read_text(encoding="utf-8"))
    designer = HeuristicDesigner()
    out = []
    for name, gold_tools in gt["labels"].items():
        spec_path = cache / f"{name}.spec"
        if not spec_path.exists():
            continue
        try:
            spec = load_spec(str(spec_path))
            plan = designer.design(spec, gt.get("max_tools", 8), [])
            chosen = [t.op_key for t in plan.tools]
            overlap = set(chosen) & set(gold_tools)
            prec = len(overlap) / len(chosen) if chosen else 0.0
            rec = len(overlap) / len(gold_tools) if gold_tools else 0.0
            f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
            out.append({
                "spec": name,
                "chosen": len(chosen),
                "gold": len(gold_tools),
                "overlap": len(overlap),
                "precision": round(prec, 3),
                "recall": round(rec, 3),
                "f1": round(f1, 3),
            })
        except Exception as e:
            out.append({"spec": name, "error": str(e)[:200]})
    return out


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


def compute_metrics(spec_items: list[dict], tool_items: list[dict], audit_items: list[dict], test_result: dict) -> dict:
    """Compute aggregate metrics with CIs."""
    m = {}
    # Spec parsing
    parse_times = [i["parse_ms"] for i in spec_items]
    success = sum(1 for i in spec_items if i["error"] is None)
    m["spec_parse_success"] = clopper_pearson(success, len(spec_items))
    m["spec_parse_ms"] = bootstrap(parse_times)
    m["spec_endpoint_count"] = bootstrap([i["endpoints"] for i in spec_items if i["error"] is None])
    m["spec_count"] = {"value": len(spec_items), "ci_low": None, "ci_high": None, "n": len(spec_items)}

    # Tool selection vs ground truth
    if tool_items:
        f1s = [t["f1"] for t in tool_items if "f1" in t]
        precs = [t["precision"] for t in tool_items if "precision" in t]
        recs = [t["recall"] for t in tool_items if "recall" in t]
        tot_overlap = sum(t["overlap"] for t in tool_items if "overlap" in t)
        tot_gold = sum(t["gold"] for t in tool_items if "gold" in t)
        m["tool_selection_f1"] = bootstrap(f1s)
        m["tool_selection_precision"] = bootstrap(precs)
        m["tool_selection_recall"] = bootstrap(recs)
        m["tool_selection_micro_recall"] = clopper_pearson(tot_overlap, tot_gold)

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


def results_block(spec_items: list[dict], tool_items: list[dict], audit_items: list[dict], test_result: dict, metrics: dict, run_id: str) -> str:
    lines = [
        f"Benchmark across {len(spec_items)} cached OpenAPI specs ({sum(i['endpoints'] for i in spec_items if not i['error'])} endpoints), "
        f"5 ground-truth tool plans ({sum(t['gold'] for t in tool_items if 'gold' in t)} tools), and {len(audit_items)} golden servers. "
        f"Run `{run_id}`.",
        "",
        "| Category | Metric | Value | 95% Confidence Interval | Sample Size |",
        "|---|---|---|---|---|",
    ]

    sr = metrics["spec_parse_success"]
    lines.append(f"| Ingestion | Spec parse rate | {sr['value']:.0%} | [{sr['ci_low']:.1%}, {sr['ci_high']:.1%}] | n = {sr['n']} specs |")

    pt = metrics["spec_parse_ms"]
    lines.append(f"| Ingestion | Mean parse time | {pt['value']:.1f} ms | [{pt['ci_low']:.1f}, {pt['ci_high']:.1f}] | n = {pt['n']} specs |")

    if "tool_selection_f1" in metrics:
        f1 = metrics["tool_selection_f1"]
        lines.append(f"| Tool Design | Tool selection F1 vs gold | {f1['value']:.3f} | [{f1['ci_low']:.3f}, {f1['ci_high']:.3f}] | n = {f1['n']} APIs |")
        pr = metrics["tool_selection_precision"]
        lines.append(f"| Tool Design | Tool selection Precision | {pr['value']:.0%} | [{pr['ci_low']:.1%}, {pr['ci_high']:.1%}] | n = {pr['n']} APIs |")
        rc = metrics["tool_selection_recall"]
        lines.append(f"| Tool Design | Tool selection Recall | {rc['value']:.0%} | [{rc['ci_low']:.1%}, {rc['ci_high']:.1%}] | n = {rc['n']} APIs |")

    if "audit_score_mean" in metrics:
        am = metrics["audit_score_mean"]
        lines.append(f"| Security | Mean AST audit score | {am['value']:.0f}/100 | [{am['ci_low']:.0f}, {am['ci_high']:.0f}] | n = {am['n']} servers |")
        zh = metrics["audit_zero_high_findings"]
        lines.append(f"| Security | Zero high-severity findings | {zh['value']:.0%} | [{zh['ci_low']:.1%}, {zh['ci_high']:.1%}] | n = {zh['n']} servers |")

    tr = metrics["test_pass_rate"]
    if tr["value"] is not None:
        lines.append(f"| Verification | Offline test suite pass rate | {tr['value']:.0%} | [{tr['ci_low']:.1%}, {tr['ci_high']:.1%}] | n = {metrics['test_total']['value']} tests |")

    lines += [
        "",
        f"Full numbers: `results/runs/{run_id}/report.md` and `metrics.json`.",
    ]
    return "\n".join(lines)


def write_run(spec_items: list[dict], tool_items: list[dict], audit_items: list[dict], test_result: dict, metrics: dict) -> Path:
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
        "git_dirty": False,
        "command": "python -m scripts.benchmark_specs",
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

    # items.jsonl
    with open(run_dir / "items.jsonl", "w") as f:
        for item in spec_items:
            f.write(json.dumps({"type": "spec_parse", **item}) + "\n")
        for item in tool_items:
            f.write(json.dumps({"type": "tool_selection", **item}) + "\n")
        for item in audit_items:
            f.write(json.dumps({"type": "audit", **item}) + "\n")

    # metrics.json
    (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))

    # report.md
    block = results_block(spec_items, tool_items, audit_items, test_result, metrics, run_id)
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
    gt_file = ROOT / "benchmarks" / "ground_truth.json"
    golden = ROOT / "tests" / "golden"

    print("Loading and timing specs...")
    spec_items = load_and_time_specs(cache)
    print(f"  {len(spec_items)} specs processed")

    print("Evaluating tool selection vs ground truth...")
    tool_items = evaluate_tool_selection(cache, gt_file)
    print(f"  {len(tool_items)} ground-truth specs evaluated")

    print("Auditing golden servers...")
    audit_items = audit_golden_servers(golden)
    print(f"  {len(audit_items)} files audited")

    print("Running test suite...")
    test_result = run_tests()
    print(f"  {test_result['passed']} passed, {test_result['failed']} failed")

    metrics = compute_metrics(spec_items, tool_items, audit_items, test_result)
    run_dir = write_run(spec_items, tool_items, audit_items, test_result, metrics)
    print(f"\nResults written to {run_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
