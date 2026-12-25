"""Score a model on ACEBench's English single-turn questions (a benchmark no training choice has used).

    git clone https://github.com/chenchen0103/ACEBench && git -C ACEBench checkout 56dd66cf
    python -m finetune.acebench run base --model Qwen/Qwen3-1.7B --bench ACEBench             # GPU, vLLM environment
    python -m finetune.acebench run base-thinking --model Qwen/Qwen3-1.7B --bench ACEBench --thinking
    python -m finetune.acebench compare base sft --bench ACEBench
    python -m finetune.acebench selftest --bench ACEBench                                      # CPU

Differences from the official harness, so these numbers are not comparable with its leaderboard:
the tools go through the model's own tool-calling format instead of a text prompt, and the
"irrelevant" and "incomplete" questions count as correct when the model makes no call (officially
the model must also use a set phrase, or name the missing parameters). Calls are judged by
ACEBench's own checker.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

from finetune.bfcl import paired

HERE = Path(__file__).parent
COMMIT = "56dd66cf6439b0d9655ee1b353e4cd745c6f664e"
CALLS = ["normal_single_turn_single_function", "normal_single_turn_parallel_function", "normal_similar_api"] + [
    f"normal_atom_{kind}" for kind in ("bool", "enum", "list", "number", "object_deep", "object_short")
]
NO_CALLS = ["special_irrelevant", "special_incomplete"]
_TURN = re.compile(r"^(user|system):", re.M)


def turns(question: str) -> list[dict[str, str]]:
    """ACEBench writes a conversation as one text; its "system:" lines are the assistant's replies."""
    parts = _TURN.split(question)
    if len(parts) == 1:
        return [{"role": "user", "content": question.strip()}]
    pairs = zip(parts[1::2], parts[2::2], strict=True)
    return [{"role": "user" if who == "user" else "assistant", "content": text.strip()} for who, text in pairs]


def load(bench: Path) -> list[dict[str, Any]]:
    folder = bench / "data_all" / "data_en"
    out = []
    for category in CALLS + NO_CALLS:
        answers = {r["id"]: r["ground_truth"] for r in _jsonl(folder / "possible_answer" / f"data_{category}.json")}
        for row in _jsonl(folder / f"data_{category}.json"):
            if row["id"] not in answers:
                continue  # one question has no published answer
            tools = [
                {"name": t["name"], "description": t.get("description", ""), "parameters": t.get("parameters") or t.get("arguments") or {}}
                for t in row["function"]
            ]  # fmt: skip
            out.append({"id": row["id"], "category": category, "question": row["question"], "time": row.get("time", ""),
                        "tools": tools, "answer": answers[row["id"]]})  # fmt: skip
    return out


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def messages(row: dict[str, Any]) -> list[dict[str, str]]:
    now = [{"role": "system", "content": row["time"]}] if row["time"] else []
    return now + turns(row["question"])


def calls(text: str) -> list[dict[str, Any]] | None:
    """The calls in a reply as ACEBench's checker wants them; None when the reply is unusable."""
    if "<think>" in text and "</think>" not in text:
        return None
    text = text.split("</think>")[-1]
    out = []
    for raw in re.findall(r"<tool_call>\s*(.*?)\s*</tool_call>", text, re.S):
        try:
            call = json.loads(raw)
            out.append({call["name"]: call.get("arguments") or {}})
        except (ValueError, TypeError, KeyError):
            return None
    return None if not out and ("<tool_call>" in text or not text.strip()) else out


def correct(row: dict[str, Any], made: list[dict[str, Any]] | None, checker: Any) -> bool:
    if made is None:
        return False
    if row["category"] in NO_CALLS:
        return not made
    if not made:
        return False
    options = row["answer"] if isinstance(row["answer"], list) else [row["answer"]]
    for option in options:
        try:
            # The checker edits what it is given.
            args = copy.deepcopy((row["tools"], made, option))
            if checker(*args, row["question"], row["category"])["valid"]:
                return True
        except Exception:  # noqa: BLE001 - it raises on some malformed arguments, which are wrong answers
            continue
    return False


def official_checker(bench: Path) -> Any:
    sys.path.insert(0, str(bench.resolve()))
    from model_eval.checker import normal_checker

    return normal_checker


def run(label: str, model: str, bench: Path, out: Path, thinking: bool) -> None:
    from vllm import LLM, SamplingParams

    rows = load(bench)
    llm = LLM(model, dtype="half", gpu_memory_utilization=0.88, max_model_len=16384, max_num_seqs=64, seed=7)
    tok = llm.get_tokenizer()
    texts = [
        tok.apply_chat_template(messages(r), tools=[{"type": "function", "function": t} for t in r["tools"]],
                                tokenize=False, add_generation_prompt=True, enable_thinking=thinking)
        for r in rows
    ]  # fmt: skip
    done = llm.generate(texts, SamplingParams(temperature=0, max_tokens=4096), use_tqdm=False)
    out.mkdir(parents=True, exist_ok=True)
    with (out / f"{label}.jsonl").open("w", encoding="utf-8") as f:
        for r, d in zip(rows, done, strict=True):
            record = {"id": r["id"], "reply": d.outputs[0].text, "tokens": len(d.outputs[0].token_ids)}
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def compare(before: str, after: str, bench: Path, out: Path) -> dict[str, Any]:
    checker, rows = official_checker(bench), load(bench)
    marks = []
    for label in (before, after):
        replies = {r["id"]: r["reply"] for r in _jsonl(out / f"{label}.jsonl")}
        marks.append({r["id"]: correct(r, calls(replies[r["id"]]), checker) for r in rows})
    report: dict[str, Any] = {"before": before, "after": after, "acebench_commit": COMMIT}
    for name, group in {"calls": CALLS, "no call is right": NO_CALLS, **{c: [c] for c in CALLS + NO_CALLS}}.items():
        ids = [r["id"] for r in rows if r["category"] in group]
        report[name] = paired([marks[0][i] for i in ids], [marks[1][i] for i in ids])
    return report


def selftest(bench: Path) -> dict[str, Any]:
    """Feed the published answers to the scorer. Any that fail are questions no model can get right."""
    checker, failed, total = official_checker(bench), [], 0
    for row in load(bench):
        if row["category"] in NO_CALLS:
            continue
        total += 1
        option = row["answer"][0] if isinstance(row["answer"], list) else row["answer"]
        made = [{re.sub(r"_\d+$", "", name): arguments} for name, arguments in option.items()]
        if not correct(row, made, checker):
            failed.append(row["id"])
    return {"questions": total, "published_answer_rejected": len(failed), "ids": failed}


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument("step", choices=("run", "compare", "selftest"))
    p.add_argument("labels", nargs="*")
    p.add_argument("--model")
    p.add_argument("--bench", type=Path, required=True)
    p.add_argument("--out", type=Path, default=HERE / "out" / "acebench")
    p.add_argument("--thinking", action="store_true")
    a = p.parse_args()
    if a.step == "selftest":
        print(json.dumps(selftest(a.bench), indent=2))
    elif a.step == "run" and len(a.labels) == 1 and a.model:
        run(a.labels[0], a.model, a.bench, a.out, a.thinking)
    elif a.step == "compare" and len(a.labels) == 2:
        print(json.dumps(compare(*a.labels, a.bench, a.out), indent=2))
    else:
        p.error("run needs one label and --model; compare needs two labels")


if __name__ == "__main__":
    main()
