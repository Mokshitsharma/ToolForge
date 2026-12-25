"""Sample answers from the base model, to teach its direct-answer mode what it works out by thinking.

    python -m finetune.distill prompts                       # CPU: writes finetune/data/prompts.jsonl
    python -m finetune.distill sample --shard 0/2 --out DIR  # GPU, in the vLLM environment
    python -m finetune.distill gate DIR                      # CPU: does thinking help on these prompts?

See docs/tool-calling-model-plan-2.md for the rules.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
MODEL = "Qwen/Qwen3-1.7B"
_CALL = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S)


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def answer(text: str) -> str | None:
    """A comparable form of a reply: its calls in any order, "none" for no call, None if unusable."""
    if "<think>" in text and "</think>" not in text:
        return None  # ran out of room while thinking
    text = text.split("</think>")[-1]
    calls = []
    for raw in _CALL.findall(text):
        try:
            call = json.loads(raw)
            calls.append(canonical(call["name"], call.get("arguments") or {}))
        except (ValueError, TypeError, KeyError):
            return None
    if not calls:
        return None if "<tool_call>" in text or not text.strip() else "none"
    return json.dumps(sorted(calls))


def canonical(name: str, arguments: Any) -> str:
    def tidy(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: tidy(x) for k, x in v.items()}
        if isinstance(v, list):
            return [tidy(x) for x in v]
        if isinstance(v, str):
            return re.sub(r"\s+", " ", v.strip().lower())
        return float(v) if isinstance(v, int) and not isinstance(v, bool) else v

    return json.dumps([name, tidy(arguments)], sort_keys=True, ensure_ascii=False)


def expected(row: dict[str, Any]) -> str:
    last = json.loads(row["messages"])[-1]
    calls = [canonical(c["function"]["name"], c["function"]["arguments"]) for c in last.get("tool_calls") or []]
    return json.dumps(sorted(calls)) if calls else "none"


def build_prompts(train: list[dict], val: list[dict], swaps: int, seed: int) -> list[dict[str, Any]]:
    def prompt(row: dict, split: str, kind: str, tools: str) -> dict[str, Any]:
        want = "none" if kind == "swapped" else expected(row)
        history = json.dumps(json.loads(row["messages"])[:-1], ensure_ascii=False)
        return {"id": f"{row['id']}/{kind}", "split": split, "kind": kind, "tools": tools, "messages": history, "expected": want}

    rng = random.Random(seed)
    out = []
    for split, rows, count in (("val", val, max(1, swaps // 12)), ("train", train, swaps)):
        part = [prompt(r, split, r["kind"], r["tools"]) for r in rows if r["kind"] == "call" or r["source"] == "when2call"]
        first = [r for r in rows if r["kind"] == "call" and len(json.loads(r["messages"])) == 2]
        names = {r["id"]: {t["function"]["name"] for t in json.loads(r["tools"])} for r in first}
        for row in rng.sample(first, min(count, len(first))):
            other = rng.choice(first)
            if not names[row["id"]] & names[other["id"]]:
                part.append(prompt(row, split, "swapped", other["tools"]))
        rng.shuffle(part)
        out += part  # validation first, so an early stop still leaves a full validation set
    return out


def sample(prompts: list[dict], shard: str, out: Path, hours: float) -> None:
    from vllm import LLM, SamplingParams

    end = time.time() + hours * 3600
    index, count = map(int, shard.split("/"))
    prompts = prompts[index::count]
    llm = LLM(MODEL, dtype="half", gpu_memory_utilization=0.88, max_model_len=8192, max_num_seqs=128, seed=7)
    tok = llm.get_tokenizer()

    def text(p: dict, thinking: bool) -> str:
        return tok.apply_chat_template(
            json.loads(p["messages"]), tools=json.loads(p["tools"]), tokenize=False,
            add_generation_prompt=True, enable_thinking=thinking,
        )  # fmt: skip

    prompts = [p for p in prompts if len(tok(text(p, True))["input_ids"]) < 5500]
    direct = SamplingParams(temperature=0, max_tokens=512)
    think = SamplingParams(temperature=0.6, top_p=0.95, top_k=20, n=4, max_tokens=2048)

    if index == 0:  # one request at a time, on prompts both modes share
        speed = {}
        probe = [p for p in prompts if p["kind"] == "call"][:40]
        llm.generate([text(p, False) for p in probe[:2]], direct, use_tqdm=False)
        for name, thinking in (("direct", False), ("thinking", True)):
            seconds, tokens = [], []
            for p in probe:
                began = time.perf_counter()
                done = llm.generate([text(p, thinking)], SamplingParams(temperature=0, max_tokens=2048), use_tqdm=False)
                seconds.append(time.perf_counter() - began)
                tokens.append(len(done[0].outputs[0].token_ids))
            speed[name] = {"seconds": seconds, "tokens": tokens}
        (out / "speed.json").write_text(json.dumps(speed), encoding="utf-8")

    with (out / f"samples_{index}.jsonl").open("w", encoding="utf-8") as f:
        for start in range(0, len(prompts), 256):
            if time.time() > end:
                print("time is up at", start, "of", len(prompts), flush=True)
                break
            batch = prompts[start : start + 256]
            fast = llm.generate([text(p, False) for p in batch], direct, use_tqdm=False)
            slow = llm.generate([text(p, True) for p in batch], think, use_tqdm=False)
            for p, a, b in zip(batch, fast, slow, strict=True):
                record = {"id": p["id"], "direct": a.outputs[0].text, "thinking": [o.text for o in b.outputs],
                          "tokens": [len(a.outputs[0].token_ids), *(len(o.token_ids) for o in b.outputs)]}  # fmt: skip
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            f.flush()
            print(time.strftime("%H:%M:%S"), "done", start + len(batch), "of", len(prompts), flush=True)


def agreed(record: dict[str, Any], votes: int = 3) -> str | None:
    """The answer at least `votes` thinking samples share, or None."""
    counts = Counter(a for t in record["thinking"] if (a := answer(t)) is not None)
    best = counts.most_common(1)
    return best[0][0] if best and best[0][1] >= votes else None


def gate(folder: Path, prompts: list[dict]) -> dict[str, Any]:
    from finetune.bfcl import paired

    by_id = {p["id"]: p for p in prompts}
    records = [r for path in sorted(folder.glob("samples_*.jsonl")) for r in read(path)]
    report: dict[str, Any] = {"prompts_answered": len(records)}
    for split in ("val", "train"):
        for kind in ("call", "no_call", "swapped"):
            rows = [(by_id[r["id"]], r) for r in records if by_id[r["id"]]["split"] == split and by_id[r["id"]]["kind"] == kind]
            if not rows:
                continue
            before = [answer(r["direct"]) == p["expected"] for p, r in rows]
            report[f"{split}/{kind}"] = {
                "thinking_against_direct": paired(before, [answer(r["thinking"][0]) == p["expected"] for p, r in rows]),
                "agreed_share": round(sum(agreed(r) is not None for _, r in rows) / len(rows), 3),
                "agreed_and_correct_share": round(sum(agreed(r) == p["expected"] for p, r in rows) / len(rows), 3),
            }
    report["mean_tokens"] = {
        "direct": round(sum(r["tokens"][0] for r in records) / len(records), 1),
        "thinking": round(sum(r["tokens"][1] for r in records) / len(records), 1),
    }
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument("step", choices=("prompts", "sample", "gate"))
    p.add_argument("folder", nargs="?", type=Path)
    p.add_argument("--data", type=Path, default=HERE / "data")
    p.add_argument("--swaps", type=int, default=2400)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--shard", default="0/1")
    p.add_argument("--out", type=Path, default=HERE / "out" / "distill")
    p.add_argument("--hours", type=float, default=4)
    a = p.parse_args()
    path = a.data / "prompts.jsonl"
    if a.step == "prompts":
        rows = build_prompts(read(a.data / "train.jsonl"), read(a.data / "val.jsonl"), a.swaps, a.seed)
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
        print(Counter(f"{r['split']}/{r['kind']}" for r in rows))
    elif a.step == "sample":
        a.out.mkdir(parents=True, exist_ok=True)
        sample(read(path), a.shard, a.out, a.hours)
    else:
        print(json.dumps(gate(a.folder or a.out, read(path)), indent=2))


if __name__ == "__main__":
    main()
