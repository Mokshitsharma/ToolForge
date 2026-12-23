"""Offline benchmark: load every cached spec, run the AST auditor on the golden
generated servers and planted flaw corpus, and measure parse times, tool selection, and audit scores.

    python -m scripts.benchmark_specs [--designer {heuristic,llm}]

Writes results/runs/<ts>-toolforge-eval/ with manifest.json, metrics.json,
items.jsonl, report.md, and updates results/index.sqlite + results/latest.json.
Also regenerates the README <!-- RESULTS:START --> block.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from scripts.stats import bootstrap, clopper_pearson  # noqa: E402

LLM_CACHE = ROOT / "benchmarks" / "llm_designer_answers.json"
LLM_KEYS = {"groq": "GROQ_API_KEY", "gemini": "GEMINI_API_KEY"}  # free tiers only
LLM_REPEATS = 3


def _git_dirty() -> bool:
    try:
        return bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, stderr=subprocess.DEVNULL).strip())
    except Exception:
        return True


def _git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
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


def _prf(chosen: list[str], gold: list[str]) -> tuple[float, float, float]:
    overlap = len(set(chosen) & set(gold))
    prec = overlap / len(chosen) if chosen else 0.0
    rec = overlap / len(gold) if gold else 0.0
    return prec, rec, (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0


def _stop_reason(exc: Exception) -> str:
    quota = 429 in (getattr(exc, "status_code", None), getattr(exc, "code", None))
    return f"stopped early, {'quota reached' if quota else 'provider error'}: {type(exc).__name__}"


def _score_llm_designer(cache: Path, gt: dict, meta: dict, pace: float) -> tuple[list[dict], dict]:
    """First plan of the LLM designer (no checker feedback), LLM_REPEATS times per API.

    Every answer is saved to LLM_CACHE as it arrives. Calls are `pace` seconds apart, and
    the first quota error ends the run; running again continues where it stopped. An API
    is only scored once all its repeats exist. An answer that is not a valid plan scores 0.
    """
    from toolforge.designer import DEFAULT_MODELS, make_designer
    from toolforge.spec_loader import load_spec

    saved = json.loads(LLM_CACHE.read_text(encoding="utf-8")) if LLM_CACHE.exists() else {}
    provider = next((p for p, k in LLM_KEYS.items() if os.environ.get(k)), None)
    if provider:
        model = os.environ.get("TOOLFORGE_MODEL") or DEFAULT_MODELS[provider]
    elif saved:
        model = next(iter(saved.values()))["model"]  # re-score saved answers without a key
    else:
        meta.update(skipped=True, reason="no provider key is set and no saved LLM answers exist")
        print(f"  [INFO] {meta['reason']}")
        return [], meta
    meta.update(provider=provider, model=model)

    designer = None
    last_call = float("-inf")
    out = []
    for name, gold in gt["labels"].items():
        spec = load_spec(str(cache / f"{name}.spec"))
        answers = []
        for repeat in range(LLM_REPEATS):
            key = f"{model}|{name}|{repeat}"
            if key not in saved and provider and not meta["reason"]:
                if designer is None:
                    designer = make_designer(provider)
                    if hasattr(designer.client, "max_retries"):
                        designer.client.max_retries = 0  # pacing replaces retries
                time.sleep(max(0.0, last_call + pace - time.monotonic()))
                last_call = time.monotonic()
                answer = {"model": model, "tools": [], "error": None}
                try:
                    plan = designer.design(spec, gt["max_tools"], [])
                    answer["tools"] = [t.op_key for t in plan.tools]
                except ValueError as exc:
                    answer["error"] = f"invalid plan: {type(exc).__name__}"
                except Exception as exc:
                    if "json_validate_failed" in str(exc):  # Groq rejected the model's own output
                        answer["error"] = "invalid plan: json_validate_failed"
                    else:
                        meta["reason"] = _stop_reason(exc)
                        print(f"  [INFO] {meta['reason']}")
                        continue
                saved[key] = answer
                LLM_CACHE.write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
                print(f"  {name} repeat {repeat + 1}: {len(answer['tools'])} tools {answer['error'] or ''}")
            if key in saved:
                answers.append(saved[key])
        if len(answers) < LLM_REPEATS:
            continue
        scores = [_prf(a["tools"], gold) for a in answers]
        prec, rec, f1 = (sum(col) / LLM_REPEATS for col in zip(*scores, strict=True))
        f1s = [score[2] for score in scores]
        out.append({
            "spec": name, "designer": "llm", "model": model, "repeats": LLM_REPEATS, "gold": len(gold),
            "precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3),
            "f1_spread": round(max(f1s) - min(f1s), 3), "invalid_plans": sum(1 for a in answers if a["error"]),
        })
    return out, meta


def evaluate_tool_selection(
    cache: Path, ground_truth_file: Path, designer_mode: str = "heuristic", pace: float = 65.0
) -> tuple[list[dict], dict]:
    """Evaluate tool selection against the AI-labelled reference in ground_truth.json.

    Supports 'heuristic' (default offline HeuristicDesigner) and 'llm' (3 repeats, saved).
    """
    from toolforge.spec_loader import load_spec

    if not ground_truth_file.exists():
        return [], {}

    gt = json.loads(ground_truth_file.read_text(encoding="utf-8"))
    out = []
    meta = {"designer": designer_mode, "skipped": False, "reason": None}

    if designer_mode == "llm":
        return _score_llm_designer(cache, gt, meta, pace)

    # Default: Heuristic Designer
    from toolforge.designer import HeuristicDesigner
    designer = HeuristicDesigner()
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
                "designer": "offline_heuristic_designer",
                "chosen": len(chosen),
                "gold": len(gold_tools),
                "overlap": len(overlap),
                "precision": round(prec, 3),
                "recall": round(rec, 3),
                "f1": round(f1, 3),
            })
        except Exception as e:
            out.append({"spec": name, "error": str(e)[:200]})
    return out, meta


def audit_golden_servers(golden_dir: Path) -> list[dict]:
    """Run AST-level audit rules on golden generated servers as regression test."""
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


def evaluate_planted_flaws(flaws_dir: Path) -> list[dict]:
    """Audit planted flaw corpus and report per-rule detection and clean false positives."""
    from toolforge.auditor import audit_tools

    if not flaws_dir.exists():
        return []

    items = []
    for py in sorted(flaws_dir.glob("*.py")):
        meta_file = py.with_suffix(".meta.json")
        meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
        src = py.read_text(encoding="utf-8")
        tools = []
        try:
            spec = importlib.util.spec_from_file_location("srv", str(py))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            tools = [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in asyncio.run(mod.mcp.list_tools())]
        except Exception:
            pass

        report = audit_tools(tools, src)
        fired = {f.check for f in report.findings}
        expected = meta.get("flaw")
        is_clean = expected is None
        detected = (expected in fired) if expected else False
        is_fp = bool(fired) if is_clean else False

        items.append({
            "file": py.name,
            "category": meta.get("category", "unknown"),
            "expected_flaw": expected,
            "obfuscated": meta.get("obfuscated", False),
            "is_clean": is_clean,
            "detected": detected,
            "is_false_positive": is_fp,
            "findings_count": len(report.findings),
            "fired_rules": sorted(fired),
        })
    return items


def run_tests() -> dict:
    """Run the pytest suite and capture pass/fail counts."""
    python = str(ROOT / ".venv" / "Scripts" / "python.exe")
    if not Path(python).exists():
        python = sys.executable
    try:
        result = subprocess.run(
            [python, "-m", "pytest", "tests/", "-v", "--tb=short", "-q"],
            cwd=ROOT, capture_output=True, text=True, timeout=300,
        )
        output = result.stdout + result.stderr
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


def compute_metrics(
    spec_items: list[dict],
    tool_items: list[dict],
    audit_items: list[dict],
    flaw_items: list[dict],
    disguised_items: list[dict],
    llm_items: list[dict],
) -> dict:
    """Compute aggregate metrics with exact Clopper-Pearson and bootstrap CIs."""
    m = {}
    # Spec parsing
    parse_times = [i["parse_ms"] for i in spec_items]
    success = sum(1 for i in spec_items if i["error"] is None)
    m["spec_parse_success"] = clopper_pearson(success, len(spec_items))
    m["spec_parse_ms"] = bootstrap(parse_times)
    m["spec_endpoint_count"] = bootstrap([i["endpoints"] for i in spec_items if i["error"] is None])
    m["spec_count"] = {"value": len(spec_items), "ci_low": None, "ci_high": None, "n": len(spec_items)}

    # Tool selection vs ground truth (offline heuristic designer)
    if tool_items:
        f1s = [t["f1"] for t in tool_items if "f1" in t]
        precs = [t["precision"] for t in tool_items if "precision" in t]
        recs = [t["recall"] for t in tool_items if "recall" in t]
        m["tool_selection_f1"] = bootstrap(f1s)
        m["tool_selection_precision"] = bootstrap(precs)
        m["tool_selection_recall"] = bootstrap(recs)
        if "overlap" in tool_items[0]:
            tot_overlap = sum(t["overlap"] for t in tool_items if "overlap" in t)
            tot_gold = sum(t["gold"] for t in tool_items if "gold" in t)
            m["tool_selection_micro_recall"] = clopper_pearson(tot_overlap, tot_gold)

    # Golden servers regression check
    if audit_items:
        m["audit_zero_high_findings"] = clopper_pearson(
            sum(1 for i in audit_items if i["findings_high"] == 0),
            len(audit_items),
        )

    # Planted flaw detection corpus metrics
    if flaw_items:
        flawed = [i for i in flaw_items if not i["is_clean"]]
        clean = [i for i in flaw_items if i["is_clean"]]

        detected_flaws = sum(1 for i in flawed if i["detected"])
        m["planted_flaw_overall_detection"] = clopper_pearson(detected_flaws, len(flawed))

        plain_flaws = [i for i in flawed if not i["obfuscated"]]
        obf_flaws = [i for i in flawed if i["obfuscated"]]
        if plain_flaws:
            m["planted_flaw_plain_detection"] = clopper_pearson(
                sum(1 for i in plain_flaws if i["detected"]), len(plain_flaws)
            )
        if obf_flaws:
            m["planted_flaw_obfuscated_detection"] = clopper_pearson(
                sum(1 for i in obf_flaws if i["detected"]), len(obf_flaws)
            )

        fps = sum(1 for i in clean if i["is_false_positive"])
        m["clean_control_false_positive_rate"] = clopper_pearson(fps, len(clean))

        # Per-rule detection breakdown
        rules = {i["expected_flaw"] for i in flawed if i["expected_flaw"]}
        for rule in sorted(rules):
            sub = [i for i in flawed if i["expected_flaw"] == rule]
            k_det = sum(1 for i in sub if i["detected"])
            metric_key = f"planted_rule_{rule.replace('-', '_')}"
            m[metric_key] = clopper_pearson(k_det, len(sub))

    if disguised_items:
        flawed = [i for i in disguised_items if not i["is_clean"]]
        clean = [i for i in disguised_items if i["is_clean"]]
        m["disguised_set_detection"] = clopper_pearson(sum(1 for i in flawed if i["detected"]), len(flawed))
        m["disguised_set_false_positive_rate"] = clopper_pearson(
            sum(1 for i in clean if i["is_false_positive"]), len(clean))

    for part in ("f1", "precision", "recall"):
        if llm_items:
            m[f"llm_tool_selection_{part}"] = bootstrap([t[part] for t in llm_items])

    return m


def results_block(
    spec_items: list[dict],
    tool_items: list[dict],
    audit_items: list[dict],
    flaw_items: list[dict],
    disguised_items: list[dict],
    metrics: dict,
    run_id: str,
) -> str:
    lines = [
        f"Benchmark across {len(spec_items)} cached OpenAPI specs ({sum(i['endpoints'] for i in spec_items if not i['error'])} endpoints), "
        f"5 AI-labelled reference tool plans ({sum(t['gold'] for t in tool_items if t.get('designer') != 'llm' and 'gold' in t)} tools), "
        f"and {len(flaw_items) + len(disguised_items)} planted flaw / clean servers (all written by an AI agent). "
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
        lines.append(f"| Tool Design | Tool selection F1 vs gold (offline heuristic designer) | {f1['value']:.3f} | [{f1['ci_low']:.3f}, {f1['ci_high']:.3f}] | n = {f1['n']} APIs |")
        pr = metrics["tool_selection_precision"]
        lines.append(f"| Tool Design | Tool selection Precision | {pr['value']:.0%} | [{pr['ci_low']:.1%}, {pr['ci_high']:.1%}] | n = {pr['n']} APIs |")
        rc = metrics["tool_selection_recall"]
        lines.append(f"| Tool Design | Tool selection Recall | {rc['value']:.0%} | [{rc['ci_low']:.1%}, {rc['ci_high']:.1%}] | n = {rc['n']} APIs |")

    if "llm_tool_selection_f1" in metrics:
        model = next(t["model"] for t in tool_items if t.get("designer") == "llm")
        for part, label in (("f1", "F1"), ("precision", "precision"), ("recall", "recall")):
            v = metrics[f"llm_tool_selection_{part}"]
            lines.append(f"| Tool Design | LLM designer {label} vs the same labels (`{model}`, first plan, mean of {LLM_REPEATS} runs) | {v['value']:.3f} | [{v['ci_low']:.3f}, {v['ci_high']:.3f}] | n = {v['n']} APIs |")

    if "planted_flaw_overall_detection" in metrics:
        det = metrics["planted_flaw_overall_detection"]
        lines.append(f"| Security Audit | Planted flaw detection rate, development set (overall) | {det['value']:.0%} | [{det['ci_low']:.1%}, {det['ci_high']:.1%}] | n = {det['n']} flawed servers |")
        if "planted_flaw_plain_detection" in metrics:
            p_det = metrics["planted_flaw_plain_detection"]
            lines.append(f"| Security Audit | Development set: plain variants | {p_det['value']:.0%} | [{p_det['ci_low']:.1%}, {p_det['ci_high']:.1%}] | n = {p_det['n']} servers |")
        if "planted_flaw_obfuscated_detection" in metrics:
            o_det = metrics["planted_flaw_obfuscated_detection"]
            lines.append(f"| Security Audit | Development set: obfuscated variants | {o_det['value']:.0%} | [{o_det['ci_low']:.1%}, {o_det['ci_high']:.1%}] | n = {o_det['n']} servers |")
        fp = metrics["clean_control_false_positive_rate"]
        lines.append(f"| Security Audit | False positive rate on clean controls, development set | {fp['value']:.0%} | [{fp['ci_low']:.1%}, {fp['ci_high']:.1%}] | n = {fp['n']} clean servers |")

    if "disguised_set_detection" in metrics:
        d = metrics["disguised_set_detection"]
        lines.append(f"| Security Audit | Second planted set, all disguised, written after the rules were frozen | {d['value']:.0%} | [{d['ci_low']:.1%}, {d['ci_high']:.1%}] | n = {d['n']} flawed servers |")
        fp = metrics["disguised_set_false_positive_rate"]
        lines.append(f"| Security Audit | False positive rate on its clean look-alikes | {fp['value']:.0%} | [{fp['ci_low']:.1%}, {fp['ci_high']:.1%}] | n = {fp['n']} clean servers |")

    if "audit_zero_high_findings" in metrics:
        zh = metrics["audit_zero_high_findings"]
        lines.append(f"| Security Audit | Zero high-severity findings (golden servers) | {zh['value']:.0%} | [{zh['ci_low']:.1%}, {zh['ci_high']:.1%}] | n = {zh['n']} golden servers |")

    lines += [
        "",
        f"Full numbers: `results/runs/{run_id}/report.md` and `metrics.json`.",
    ]
    return "\n".join(lines)


def write_run(
    spec_items: list[dict],
    tool_items: list[dict],
    audit_items: list[dict],
    flaw_items: list[dict],
    disguised_items: list[dict],
    test_result: dict,
    metrics: dict,
    tool_meta: dict,
) -> Path:
    ts = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    run_id = f"{ts}-toolforge-eval"
    run_dir = ROOT / "results" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    git_sha = _git_sha()
    manifest = {
        "run_id": run_id,
        "project": "toolforge",
        "started_at": datetime.now(UTC).isoformat(),
        "git_sha": git_sha,
        "git_dirty": _git_dirty(),
        "designer_mode": tool_meta.get("designer", "heuristic"),
        "command": " ".join(["python -m scripts.benchmark_specs", *sys.argv[1:]]),
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

    # items.jsonl
    with open(run_dir / "items.jsonl", "w") as f:
        for item in spec_items:
            f.write(json.dumps({"type": "spec_parse", **item}) + "\n")
        for item in tool_items:
            f.write(json.dumps({"type": "tool_selection", **item}) + "\n")
        for item in audit_items:
            f.write(json.dumps({"type": "golden_audit", **item}) + "\n")
        for item in flaw_items:
            f.write(json.dumps({"type": "planted_flaw_audit", **item}) + "\n")
        for item in disguised_items:
            f.write(json.dumps({"type": "disguised_flaw_audit", **item}) + "\n")

    # metrics.json
    (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))

    # report.md
    block = results_block(spec_items, tool_items, audit_items, flaw_items, disguised_items, metrics, run_id)
    report_lines = [
        "# ToolForge Benchmark & Security Audit Report",
        "",
        block,
        "",
        "## Planted Flaw Audit Detection Breakdown",
        "",
        "| Rule Name | Category | Planted Servers | Detected | Detection Rate (Exact CP 95% CI) |",
        "|---|---|---|---|---|",
    ]
    flawed = [i for i in flaw_items if not i["is_clean"]]
    rules = sorted({i["expected_flaw"] for i in flawed if i["expected_flaw"]})
    for r in rules:
        sub = [i for i in flawed if i["expected_flaw"] == r]
        det = sum(1 for i in sub if i["detected"])
        cp = clopper_pearson(det, len(sub))
        cat = sub[0]["category"]
        report_lines.append(f"| `{r}` | {cat} | {len(sub)} | {det} | **{cp['value']:.0%}** [{cp['ci_low']:.1%}, {cp['ci_high']:.1%}] |")

    report_lines += [
        "",
        "### What still gets through",
        "",
        "The set above was used while improving the rules, so its rates are not evidence of general detection.",
        "",
        *(f"- development set: `{i['file']}` ({i['expected_flaw']})" for i in flawed if not i["detected"]),
        *(f"- second set: `{i['file']}` ({i['expected_flaw']})" for i in disguised_items if not i["is_clean"] and not i["detected"]),
    ]
    (run_dir / "report.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    # index.sqlite
    db_path = ROOT / "results" / "index.sqlite"
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, kind TEXT, path TEXT, manifest TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS metrics (run_id TEXT, name TEXT, value REAL, ci_low REAL, ci_high REAL, n INTEGER, PRIMARY KEY (run_id, name))")
    con.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?)", (run_id, "benchmark", str(run_dir.relative_to(ROOT)), json.dumps(manifest)))
    for k, v in metrics.items():
        if isinstance(v, dict) and v.get("value") is not None:
            con.execute("INSERT OR REPLACE INTO metrics VALUES (?,?,?,?,?,?)",
                        (run_id, k, v["value"], v.get("ci_low"), v.get("ci_high"), v.get("n")))
    con.commit()
    con.close()

    # latest.json
    latest = ROOT / "results" / "latest.json"
    cur = json.loads(latest.read_text()) if latest.exists() else {}
    cur["benchmark"] = (run_dir.relative_to(ROOT)).as_posix()
    latest.write_text(json.dumps(cur, indent=2) + "\n")

    # Update README <!-- RESULTS:START --> block
    readme = ROOT / "README.md"
    if readme.exists():
        text = readme.read_text(encoding="utf-8")
        start_tag, end_tag = "<!-- RESULTS:START -->", "<!-- RESULTS:END -->"
        if start_tag in text and end_tag in text:
            pre, rest = text.split(start_tag, 1)
            _, post = rest.split(end_tag, 1)
            readme.write_text(f"{pre}{start_tag}\n{block}\n{end_tag}{post}", encoding="utf-8")

    print("\n" + block)
    return run_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ToolForge Offline Benchmark & Security Evaluation")
    parser.add_argument("--designer", choices=["heuristic", "llm"], default="heuristic",
                        help="Designer to evaluate for tool selection ('heuristic' or 'llm')")
    parser.add_argument("--pace", type=float, default=65.0,
                        help="Seconds between LLM calls (default keeps Groq's free tier under 8k tokens a minute)")
    parser.add_argument("--skip-tests", action="store_true", help="Skip running pytest suite")
    args = parser.parse_args(argv)

    cache = ROOT / "benchmarks" / "spec_cache"
    gt_file = ROOT / "benchmarks" / "ground_truth.json"
    golden = ROOT / "tests" / "golden"
    flaws_dir = ROOT / "benchmarks" / "planted_flaws"

    print("1. Loading and timing cached specs...")
    spec_items = load_and_time_specs(cache)
    print(f"   {len(spec_items)} specs processed")

    print(f"2. Evaluating tool selection vs ground truth (designer: {args.designer})...")
    tool_items, tool_meta = evaluate_tool_selection(cache, gt_file)
    llm_items: list[dict] = []
    if args.designer == "llm":
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
        llm_items, tool_meta = evaluate_tool_selection(cache, gt_file, designer_mode="llm", pace=args.pace)
    print(f"   {len(tool_items)} ground-truth specs evaluated, {len(llm_items)} with the LLM designer")

    print("3. Auditing golden servers (regression check)...")
    audit_items = audit_golden_servers(golden)
    print(f"   {len(audit_items)} golden files checked")

    print("4. Auditing planted flaw corpus and clean controls...")
    flaw_items = evaluate_planted_flaws(flaws_dir)
    disguised_items = evaluate_planted_flaws(ROOT / "benchmarks" / "disguised_flaws")
    print(f"   {len(flaw_items) + len(disguised_items)} planted flaw / clean servers audited")

    print("5. Verifying test suite...")
    if args.skip_tests or os.environ.get("SKIP_PYTEST") == "1":
        test_result = {}
        print("   not run")
    else:
        test_result = run_tests()
        print(f"   {test_result['passed']} passed, {test_result['failed']} failed")

    metrics = compute_metrics(spec_items, tool_items, audit_items, flaw_items, disguised_items, llm_items)
    run_dir = write_run(spec_items, tool_items + llm_items, audit_items, flaw_items, disguised_items,
                        test_result, metrics, tool_meta)
    print(f"\nBenchmark completed successfully! Run saved to: {run_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
