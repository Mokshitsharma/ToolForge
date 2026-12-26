"""Training rows where a tool looks right but should not be called, and the checks for them (plan 3).

    python -m finetune.near_miss build --bench ACEBench       # CPU: finetune/data_C, data_D and near_val.jsonl
    python -m finetune.near_miss val LABEL --model M          # GPU: answers on the validation prompts
    python -m finetune.near_miss test LABEL --model M         # GPU: answers on When2Call's test questions
    python -m finetune.near_miss compare val|test BEFORE AFTER

Three kinds of row, all with "no call" as the right answer:
  * ask:    When2Call replies that ask for a detail, kept only if the tool requires it and has no default
  * refuse: When2Call replies that say no offered tool can do it (at least one tool is offered)
  * flip:   a ToolACE call whose tool gets one more required argument, one the user never gave
See docs/tool-calling-model-plan-3.md for the rules.
"""

from __future__ import annotations

import argparse
import copy
import json
import random
import re
from collections import Counter
from pathlib import Path
from typing import Any

from finetune import prepare_data as pd
from finetune.bfcl import paired
from finetune.distill import acebench_leaks, answer, read

HERE = Path(__file__).parent
TEST = ("nvidia/When2Call", pd.SOURCES["when2call"][1], "test/when2call_test_mcq.jsonl")
MIXES = {"C": {"ask": 9999, "refuse": 600, "flip": 0, "swapped": 600},
         "D": {"ask": 9999, "refuse": 1500, "flip": 300, "swapped": 600}}  # fmt: skip


def words(text: str) -> set[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text).replace("_", " ").lower()
    return {w[:-1] if w.endswith("s") and len(w) > 3 else w for w in re.findall(r"[a-z0-9]+", text)}


def has_default(schema: dict[str, Any]) -> bool:
    return "default" in schema or "default" in str(schema.get("description", "")).lower()


def asks_for_required(tools: list[dict], reply: str) -> bool:
    """True if every argument the reply names is required and has no default, and it names at least one."""
    said, named = words(reply), []
    for tool in tools:
        params = tool["function"]["parameters"]
        for name, schema in params["properties"].items():
            if words(name) and words(name) <= said:
                named.append(name in params["required"] and not has_default(schema))
    return bool(named) and all(named)


def flip(row: dict[str, Any]) -> dict[str, Any] | None:
    """The same question, but the called tool now requires an argument the public answer had left out."""
    tools, messages = copy.deepcopy(row["tools"]), row["messages"]
    calls = messages[-1].get("tool_calls") or []
    if len(messages) != 2 or len(calls) != 1:
        return None
    made = calls[0]["function"]
    tool = next(t["function"] for t in tools if t["function"]["name"] == made["name"])
    params, asked = tool["parameters"], words(messages[0]["content"])
    for name, schema in params["properties"].items():
        text = str(schema.get("description") or "")
        free = name not in params["required"] and name not in made["arguments"] and not has_default(schema)
        # An optional wording, or a word of the argument's name in the question, makes the case unclear.
        if free and schema.get("type") != "boolean" and "optional" not in text.lower() and not words(name) & asked:
            params["required"].append(name)
            label = name.replace("_", " ")
            detail = f" ({text.strip().rstrip('.')})" if text else ""
            reply = f"To do this I also need the {label}{detail}. Could you tell me which {label} to use?"
            return {**row, "tools": tools, "messages": [messages[0], {"role": "assistant", "content": reply}]}
    return None


def collect(raw: Path, leaks: list[Any]) -> tuple[dict[str, dict[str, list[dict]]], dict[str, int]]:
    """kind -> split -> rows. Splits go by question; When2Call's validation share is larger, for enough "ask" rows."""
    out: dict[str, dict[str, list[dict]]] = {k: {"train": [], "val": []} for k in ("ask", "refuse", "flip")}
    counts: Counter[str] = Counter()
    seen: set[str] = set()

    def add(kind: str, row: dict[str, Any], number: int, val_share: float) -> None:
        key = kind + json.dumps([row["tools"], row["messages"][0]], sort_keys=True)
        if key in seen:
            counts[f"{kind}: duplicate"] += 1
        elif any(leak.reason(row) for leak in leaks):
            counts[f"{kind}: overlaps a test set"] += 1
        else:
            seen.add(key)
            side = "val" if pd._hash(row["group"], 7) < int(val_share * 16**12) else "train"
            out[kind][side].append({**row, "id": f"{row['source']}-{number}-0/{kind}", "kind": "no_call"})

    for number, item in enumerate(pd._read_rows(pd.fetch(*pd.SOURCES["when2call"], raw))):
        try:
            row = pd.convert_when2call(item, questions=True)[0]
        except pd.Skip:
            continue
        reply = row["messages"][-1]["content"]
        if not row["tools"]:
            continue
        if "?" not in reply:
            add("refuse", row, number, 0.15)
        elif asks_for_required(row["tools"], reply):
            add("ask", row, number, 0.15)
        else:
            counts["ask: not clearly a required detail"] += 1
    for number, item in enumerate(pd._read_rows(pd.fetch(*pd.SOURCES["toolace"], raw))):
        try:
            changed = flip(pd.convert_toolace(item)[0])
        except pd.Skip:
            continue
        if changed:
            add("flip", changed, number, 0.05)
    counts.update({f"{k}: {side}": len(rows) for k, v in out.items() for side, rows in v.items()})
    return out, dict(sorted(counts.items()))


def build(near: dict[str, dict[str, list[dict]]], distilled: list[dict], mix: dict[str, int], seed: int = 7) -> list[dict]:
    """Plan 2's version B calls and swapped-tool rows, with its refusals replaced by near-miss rows."""

    def some(rows: list[dict], count: int) -> list[dict]:
        return sorted(rows, key=lambda r: pd._hash(r["id"], seed))[:count]

    rows = [r for r in distilled if r["kind"] == "call"]
    rows += some([r for r in distilled if r["id"].endswith("/swapped")], mix["swapped"])
    for kind in ("ask", "refuse", "flip"):
        for r in some(near[kind]["train"], mix[kind]):
            rows.append({**{k: r[k] for k in ("id", "source", "kind")},
                         **{k: json.dumps(r[k], ensure_ascii=False) for k in ("tools", "messages")}})  # fmt: skip
    random.Random(seed).shuffle(rows)
    return rows


def val_prompts(near: dict[str, dict[str, list[dict]]], old: list[dict], most: int = 300) -> list[dict[str, str]]:
    out = [{k: p[k] for k in ("id", "kind", "tools", "messages", "expected")} for p in old if p["split"] == "val" and p["kind"] != "no_call"]
    for kind, parts in near.items():
        for r in sorted(parts["val"], key=lambda r: pd._hash(r["id"], 7))[:most]:
            out.append({"id": r["id"], "kind": kind, "tools": json.dumps(r["tools"], ensure_ascii=False),
                        "messages": json.dumps(r["messages"][:-1], ensure_ascii=False), "expected": "none"})  # fmt: skip
    return out


def test_prompts(path: Path) -> list[dict[str, str]]:
    """When2Call's test questions. Calls are judged by the tool's name only."""
    out = []
    for row in read(path):
        tools, names = pd.clean_tools([json.loads(t) for t in row["tools"]])
        if row["correct_answer"] == "tool_call":
            want = names[json.loads(row["target_tool"])["name"]]
        else:
            want = "none"
        out.append({"id": row["uuid"], "kind": row["correct_answer"], "tools": json.dumps(tools, ensure_ascii=False),
                    "messages": json.dumps([{"role": "user", "content": row["question"]}], ensure_ascii=False), "expected": want})  # fmt: skip
    return out


def right(prompt: dict[str, str], reply: str) -> bool:
    got = answer(reply)
    if prompt["kind"] != "tool_call" or got in (None, "none"):
        return got == prompt["expected"]
    return {json.loads(c)[0] for c in json.loads(got)} == {prompt["expected"]}


def generate(prompts: list[dict[str, str]], model: str, out: Path) -> None:
    from vllm import LLM, SamplingParams

    llm = LLM(model, dtype="half", gpu_memory_utilization=0.88, max_model_len=8192, max_num_seqs=128, seed=7)
    tok = llm.get_tokenizer()
    texts = [
        tok.apply_chat_template(json.loads(p["messages"]), tools=json.loads(p["tools"]), tokenize=False,
                                add_generation_prompt=True, enable_thinking=False)
        for p in prompts
    ]  # fmt: skip
    done = llm.generate(texts, SamplingParams(temperature=0, max_tokens=512), use_tqdm=False)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({"id": p["id"], "reply": d.outputs[0].text}, ensure_ascii=False) for p, d in zip(prompts, done, strict=True)]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def compare(prompts: list[dict[str, str]], before: Path, after: Path) -> dict[str, Any]:
    marks = []
    for path in (before, after):
        replies = {r["id"]: r["reply"] for r in read(path)}
        marks.append([right(p, replies[p["id"]]) for p in prompts])
    report = {}
    for kind in dict.fromkeys(p["kind"] for p in prompts):
        chosen = [i for i, p in enumerate(prompts) if p["kind"] == kind]
        report[kind] = paired([marks[0][i] for i in chosen], [marks[1][i] for i in chosen])
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument("step", choices=("build", "val", "test", "compare"))
    p.add_argument("names", nargs="*")
    p.add_argument("--data", type=Path, default=HERE / "data")
    p.add_argument("--distilled", type=Path, default=HERE / "data_B" / "train.jsonl")
    p.add_argument("--bench", type=Path, help="ACEBench checkout, for build")
    p.add_argument("--out", type=Path, default=HERE / "out" / "near")
    p.add_argument("--model")
    a = p.parse_args()
    val = a.data / "near_val.jsonl"
    if a.step == "build":
        if not a.bench:
            p.error("build needs --bench")
        raw = a.data / "raw"
        questions = [json.loads(p["messages"])[0]["content"] for p in test_prompts(pd.fetch(*TEST, raw))]
        leaks = [pd.LeakFilter(*pd.read_bfcl(pd.bfcl_files(raw))), acebench_leaks(a.bench), pd.LeakFilter([], questions)]
        near, counts = collect(raw, leaks)
        report: dict[str, Any] = {"counts": counts, "versions": {}}
        distilled = [r for r in read(a.distilled) if not leaks[2].reason({"tools": [], "messages": json.loads(r["messages"])})]
        # Validation loss during training is measured on the same rows for both versions.
        held_out = {k: {"train": v["val"]} for k, v in near.items()}
        val_rows = build(held_out, read(a.distilled.with_name("val.jsonl")), {"ask": 65, "refuse": 100, "flip": 35, "swapped": 100})
        val_text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in val_rows)
        for name, mix in MIXES.items():
            rows = build(near, distilled, mix)
            folder = a.data.parent / f"data_{name}"
            folder.mkdir(exist_ok=True)
            text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
            (folder / "train.jsonl").write_text(text, encoding="utf-8", newline="\n")
            (folder / "val.jsonl").write_text(val_text, encoding="utf-8", newline="\n")
            kinds = Counter("call" if r["kind"] == "call" else r["id"].split("/")[-1] for r in rows)
            report["versions"][name] = {"rows": len(rows), "by_kind": dict(sorted(kinds.items()))}
        prompts = val_prompts(near, read(a.data / "prompts.jsonl"))
        val.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in prompts), encoding="utf-8", newline="\n")
        report["validation_prompts"] = dict(Counter(r["kind"] for r in prompts))
        (HERE / "near_miss_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(json.dumps(report, indent=2))
        return
    kind = a.names[0] if a.step == "compare" and a.names else a.step
    prompts = read(val) if kind == "val" else test_prompts(pd.fetch(*TEST, a.data / "raw"))
    if a.step == "compare" and len(a.names) == 3:
        print(json.dumps(compare(prompts, *(a.out / f"{kind}_{label}.jsonl" for label in a.names[1:])), indent=2))
    elif len(a.names) == 1 and a.model:
        generate(prompts, a.model, a.out / f"{kind}_{a.names[0]}.jsonl")
    else:
        p.error("val and test need one label and --model; compare needs val or test and two labels")


if __name__ == "__main__":
    main()
