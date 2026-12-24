"""Score a model on the Berkeley Function Calling Leaderboard, using the official bfcl-eval package.

Start a server first (vLLM, OpenAI-compatible, on port 1053), then:

    python -m finetune.bfcl base-thinking  --model Qwen/Qwen3-1.7B     # the leaderboard's own prompt
    python -m finetune.bfcl base           --model Qwen/Qwen3-1.7B     # thinking switched off
    python -m finetune.bfcl sft            --model finetune/out/merged # thinking switched off
    python -m finetune.bfcl --compare base sft                         # paired test, no server needed

The fine-tuned model is trained with thinking off, so `base` is the like-for-like comparison and
`base-thinking` shows what the untouched model can do at its best.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
ROOT = Path(os.environ.get("BFCL_PROJECT_ROOT", HERE / "out" / "bfcl")).resolve()
NO_THINKING = "<think>\n\n</think>\n\n"
GROUPS = {
    "live calls (main metric)": ["live_simple", "live_multiple", "live_parallel", "live_parallel_multiple"],
    "non-live Python calls": ["simple_python", "multiple", "parallel", "parallel_multiple"],
    "no tool fits (irrelevance)": ["irrelevance", "live_irrelevance"],
}
CATEGORIES = [c for group in GROUPS.values() for c in group]


def generate_and_score(label: str, model: str, threads: int) -> None:
    os.environ["BFCL_PROJECT_ROOT"] = str(ROOT)
    ROOT.mkdir(parents=True, exist_ok=True)
    from bfcl_eval.__main__ import evaluate, generate
    from bfcl_eval.constants.model_config import MODEL_CONFIG_MAPPING
    from bfcl_eval.model_handler.local_inference.qwen_fc import QwenFCHandler

    class NoThinking(QwenFCHandler):
        pass

    # Attached afterwards, because the package's override checks reject it inside the class body.
    NoThinking._format_prompt = lambda self, messages, function: (  # type: ignore[method-assign]
        QwenFCHandler._format_prompt(self, messages, function) + NO_THINKING
    )

    config = MODEL_CONFIG_MAPPING["Qwen/Qwen3-1.7B-FC"]
    handler = QwenFCHandler if label.endswith("-thinking") else NoThinking
    # The final summary table looks up every label scored so far, not only this one.
    for scored in (ROOT / "score").glob("*/"):
        MODEL_CONFIG_MAPPING.setdefault(scored.name, replace(config, model_name=scored.name, display_name=scored.name))
    MODEL_CONFIG_MAPPING[label] = replace(config, model_name=model, display_name=label, model_handler=handler)
    generate(
        model=[label], test_category=CATEGORIES, temperature=0.001, include_input_log=False, exclude_state_log=False,
        num_gpus=1, num_threads=threads, gpu_memory_utilization=0.9, backend="vllm", skip_server_setup=True,
        local_model_path=None, result_dir=ROOT / "result", allow_overwrite=False, run_ids=False,
        enable_lora=False, max_lora_rank=None, lora_modules=None,
    )  # fmt: skip
    evaluate(model=[label], test_category=CATEGORIES, result_dir=None, score_dir=None, partial_eval=False)


def outcomes(label: str) -> dict[str, dict[str, bool]]:
    """category -> question id -> correct. BFCL score files list only the wrong answers."""
    out: dict[str, dict[str, bool]] = defaultdict(dict)
    for category in CATEGORIES:
        results = _one(ROOT / "result" / label, f"*_{category}_result.json", category)
        scores = _one(ROOT / "score" / label, f"*_{category}_score.json", category)
        ids = [r["id"] for r in _jsonl(results)]
        summary, *wrong = _jsonl(scores)
        bad = {w["id"] for w in wrong}
        out[category] = {i: i not in bad for i in ids}
        if sum(out[category].values()) != summary["correct_count"] or len(ids) != summary["total_count"]:
            raise ValueError(f"{label}/{category}: counts do not match the official score file")
    return out


def _one(folder: Path, pattern: str, category: str) -> Path:
    found = [p for p in folder.rglob(pattern) if p.name.split("_", 2)[2].startswith(category)]
    if len(found) != 1:
        raise FileNotFoundError(f"expected one {pattern} under {folder}, found {len(found)}")
    return found[0]


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def paired(before: list[bool], after: list[bool]) -> dict[str, Any]:
    """Change in accuracy on the same questions: 95% interval, and the exact McNemar test."""
    n = len(before)
    gained = sum(b < a for b, a in zip(before, after, strict=True))
    lost = sum(b > a for b, a in zip(before, after, strict=True))
    change = (gained - lost) / n
    error = math.sqrt(max((gained + lost) / n - change**2, 0) / n)
    moved, low = gained + lost, min(gained, lost)
    p = min(1.0, 2 * sum(math.comb(moved, i) for i in range(low + 1)) / 2**moved)
    return {
        "questions": n,
        "before": round(100 * sum(before) / n, 1),
        "after": round(100 * sum(after) / n, 1),
        "change_points": round(100 * change, 1),
        "ci95_points": [round(100 * (change - 1.96 * error), 1), round(100 * (change + 1.96 * error), 1)],
        "fixed": gained,
        "broken": lost,
        "mcnemar_p": float(f"{p:.2g}"),
    }


def compare(before: str, after: str) -> dict[str, Any]:
    first, second = outcomes(before), outcomes(after)
    report: dict[str, Any] = {"before": before, "after": after}
    for name, categories in {**GROUPS, **{c: [c] for c in CATEGORIES}}.items():
        keys = [(c, i) for c in categories for i in first[c]]
        if any(first[c].keys() != second[c].keys() for c in categories):
            raise ValueError(f"{name}: the two runs answered different questions")
        report[name] = paired([first[c][i] for c, i in keys], [second[c][i] for c, i in keys])
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument("label", nargs="?")
    p.add_argument("--model")
    p.add_argument("--threads", type=int, default=32)
    p.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"))
    a = p.parse_args()
    if a.compare:
        print(json.dumps(compare(*a.compare), indent=2))
    elif a.label and a.model:
        generate_and_score(a.label, a.model, a.threads)
    else:
        p.error("give a label and --model, or --compare")


if __name__ == "__main__":
    main()
