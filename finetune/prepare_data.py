"""Build the tool-calling training data from public datasets (standard library only, runs on a CPU).

    python -m finetune.prepare_data                 # download, convert, write train/val and a report
    python -m finetune.prepare_data --no-call-share 0.3

Sources, pinned to a commit in SOURCES:
  * Team-ACE/ToolACE (Apache-2.0)   - conversations with tool calls, and some without
  * nvidia/When2Call (CC-BY-4.0)    - cases where the right answer is no call
  * BFCL (Apache-2.0)               - the TEST set; read only to remove overlapping training rows

Each output row holds one assistant reply to learn: `tools` and `messages` (JSON strings, because
argument types differ from row to row), where the last message is the target.
A row is dropped, and counted in the report, when it can't be converted faithfully.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
HUB = "https://huggingface.co"
SOURCES = {
    "toolace": ("Team-ACE/ToolACE", "6bda777c88d21e5a204703c1ee45597a8fa4f734", "data.json"),
    "when2call": ("nvidia/When2Call", "0582f7749df63a96fdc3070932e83e72396ace53", "train/when2call_train_sft.jsonl"),
}
BFCL = ("gorilla-llm/Berkeley-Function-Calling-Leaderboard", "61fc0608cfd831fcfbbaa676ebdfef0ed963eeda")

_TYPES = {
    "str": "string", "string": "string", "char": "string", "date": "string", "datetime": "string",
    "int": "integer", "integer": "integer", "long": "integer",
    "float": "number", "number": "number", "double": "number",
    "bool": "boolean", "boolean": "boolean",
    "list": "array", "array": "array", "tuple": "array", "set": "array", "arraylist": "array",
    "dict": "object", "object": "object", "hashmap": "object", "map": "object",
}  # fmt: skip
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_WORDS = re.compile(r"\w+")


class Skip(ValueError):
    """The row can't be used; the message is the reason shown in the report."""


# --- Tool schemas ----------------------------------------------------------------------


def clean_name(name: str) -> str:
    """Names as function-calling APIs accept them: letters, digits, _ and -."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip()).strip("_")[:64]


def json_type(raw: Any) -> str | None:
    """Map 'str, optional', 'List[int]', 'dict'... to a JSON Schema type; None if unknown."""
    if not isinstance(raw, str):
        return None
    head = re.split(r"[\[,(<\s]", raw.strip(), maxsplit=1)[0].lower()
    return _TYPES.get(head)


def clean_schema(schema: Any) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {}
    out = {k: v for k, v in schema.items() if v is not None and k not in ("type", "properties", "items", "required")}
    kind = json_type(schema.get("type"))
    if kind:
        out["type"] = kind
    if isinstance(schema.get("properties"), dict):
        out["properties"] = {k: clean_schema(v) for k, v in schema["properties"].items()}
    if isinstance(schema.get("items"), dict):
        out["items"] = clean_schema(schema["items"])
    if isinstance(schema.get("required"), list):
        out["required"] = list(schema["required"])
    return out


def clean_tool(tool: dict[str, Any]) -> dict[str, Any]:
    params = clean_schema(tool.get("parameters") or {})
    params["type"] = "object"
    params.setdefault("properties", {})
    # Both sources sometimes put `required` next to `parameters` instead of inside it.
    required = params.get("required") or tool.get("required") or []
    params["required"] = [r for r in required if r in params["properties"]]
    name = clean_name(str(tool.get("name", "")))
    if not name:
        raise Skip("tool without a usable name")
    return {
        "type": "function",
        "function": {"name": name, "description": str(tool.get("description") or ""), "parameters": params},
    }


def clean_tools(raw: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """The cleaned tools, and a map from each original name to its clean name."""
    tools: list[dict[str, Any]] = []
    names: dict[str, str] = {}
    for tool in raw:
        cleaned = clean_tool(tool)
        original, name = str(tool["name"]), cleaned["function"]["name"]
        if original in names:
            continue  # the same tool listed twice
        if name in names.values():
            raise Skip("two tools share a name after cleaning")
        names[original] = name
        tools.append(cleaned)
    return tools, names


# --- ToolACE call syntax: [Some Tool(a="x", b=[1, 2]), other(c=true)] ----------------------


def _split(text: str) -> list[str]:
    """Split on commas that are outside quotes and brackets."""
    parts, depth, quote, start, i = [], 0, "", 0, 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                raise Skip("call syntax not understood")
        elif ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    if quote or depth:
        raise Skip("call syntax not understood")
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


class _JsonNames(ast.NodeTransformer):
    def visit_Name(self, node: ast.Name) -> ast.AST:
        values = {"true": True, "false": False, "null": None}
        return ast.Constant(values[node.id]) if node.id in values else node


def _value(text: str) -> Any:
    try:
        value = ast.literal_eval(_JsonNames().visit(ast.parse(text.strip(), mode="eval")))
        json.dumps(value, allow_nan=False)  # sets, bytes and NaN can't be sent as arguments
        return value
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        raise Skip("argument value not understood") from None


def parse_calls(text: str, names: dict[str, str]) -> list[dict[str, Any]]:
    """Parse a ToolACE call list. Names may contain spaces, so match them against the tool list."""
    text = text.strip()
    if not (text.startswith("[") and text.endswith("]")):
        raise Skip("call syntax not understood")
    calls = []
    for part in _split(text[1:-1]):
        name = next((n for n in sorted(names, key=len, reverse=True) if part.startswith(n + "(")), None)
        if name is None or not part.endswith(")"):
            raise Skip("call to a tool that is not listed, or odd syntax")
        args: dict[str, Any] = {}
        for item in _split(part[len(name) + 1 : -1]):
            key, eq, value = item.partition("=")
            key = key.strip()
            if not eq or not key or key in args:
                raise Skip("call syntax not understood")
            args[key] = _value(value)
        calls.append({"type": "function", "function": {"name": names[name], "arguments": args}})
    if not calls:
        raise Skip("empty call list")
    return calls


def check_calls(calls: list[dict[str, Any]], tools: list[dict[str, Any]]) -> None:
    schemas = {t["function"]["name"]: t["function"]["parameters"] for t in tools}
    for call in calls:
        schema, args = schemas[call["function"]["name"]], call["function"]["arguments"]
        if set(args) - set(schema["properties"]):
            raise Skip("argument that is not in the tool's schema")
        if set(schema["required"]) - set(args):
            raise Skip("required argument missing")


# --- Row converters ----------------------------------------------------------------------


def _row(source: str, group: str, tools: list, messages: list) -> dict[str, Any]:
    kind = "call" if messages[-1].get("tool_calls") else "no_call"
    return {"source": source, "group": group, "kind": kind, "tools": tools, "messages": messages}


def convert_toolace(row: dict[str, Any]) -> list[dict[str, Any]]:
    """One training row per assistant reply. A bad later turn keeps the good rows before it."""
    system, turns = row["system"], row["conversations"]
    if "SDK syntax" in system or "JavaScript" in system[-400:]:
        raise Skip("Java or JavaScript argument syntax")
    if _CJK.search(system) or any(_CJK.search(t["value"]) for t in turns):
        raise Skip("Chinese, Japanese or Korean text")
    start = re.search(r"\[\s*\{\s*\"name\"", system)
    if not start:
        raise Skip("no tool list found")
    try:
        raw, _ = json.JSONDecoder().raw_decode(system, start.start())
    except ValueError:
        raise Skip("tool list is not valid JSON") from None
    tools, names = clean_tools(raw)
    if turns[0]["from"] != "user":
        raise Skip("does not start with the user")

    group = question_key(turns[0]["value"])
    rows: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    try:
        for turn in turns:
            text = turn["value"]
            if turn["from"] == "user":
                messages.append({"role": "user", "content": text})
            elif turn["from"] == "tool":
                messages += _tool_results(text)
            else:
                stripped = text.strip()
                if stripped.startswith("["):
                    calls = parse_calls(stripped, names)
                    check_calls(calls, tools)
                    messages.append({"role": "assistant", "content": "", "tool_calls": calls})
                elif not stripped or any(n + "(" in stripped for n in names):
                    raise Skip("empty reply, or a call mixed with text")
                else:
                    messages.append({"role": "assistant", "content": stripped})
                rows.append(_row("toolace", group, tools, list(messages)))
    except Skip:
        if not rows:
            raise
    return rows


def _tool_results(text: str) -> list[dict[str, Any]]:
    try:
        items = json.loads(text)
        return [{"role": "tool", "content": json.dumps(i["results"], ensure_ascii=False)} for i in items]
    except (ValueError, TypeError, KeyError):
        return [{"role": "tool", "content": text}]


def convert_when2call(row: dict[str, Any], questions: bool = False) -> list[dict[str, Any]]:
    tools, _ = clean_tools([json.loads(t) for t in row["tools"]])
    messages = [{"role": m["role"], "content": (m["content"] or "").strip()} for m in row["messages"]]
    if [m["role"] for m in messages] != ["user", "assistant"] or not all(m["content"] for m in messages):
        raise Skip("not a plain question and answer")
    if _CJK.search(messages[0]["content"]):
        raise Skip("Chinese, Japanese or Korean text")
    if "?" in messages[1]["content"] and not questions:
        # Many of these ask for optional details although every required one is known. The first
        # model trained on them stopped calling and asked instead, so only plain refusals are kept.
        raise Skip("reply is a clarifying question")
    return [_row("when2call", question_key(messages[0]["content"]), tools, messages)]


# --- Test-set leaks ------------------------------------------------------------------------


def question_key(text: str) -> str:
    return " ".join(_WORDS.findall(text.lower()))


def _shingles(text: str, size: int = 3) -> set[tuple[str, ...]]:
    words = question_key(text).split()
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


class LeakFilter:
    """Finds training rows that share a tool name or a (nearly) identical question with the test set."""

    def __init__(self, names: Iterable[str], questions: Iterable[str], threshold: float = 0.5) -> None:
        self.names = {clean_name(n).lower() for n in names}
        self.questions = {question_key(q) for q in questions}
        self.threshold = threshold
        self.sets = [s for q in sorted(self.questions) if (s := _shingles(q))]
        self.index: dict[tuple[str, ...], list[int]] = defaultdict(list)
        for i, shingles in enumerate(self.sets):
            for shingle in shingles:
                self.index[shingle].append(i)

    def reason(self, row: dict[str, Any]) -> str | None:
        if any(t["function"]["name"].lower() in self.names for t in row["tools"]):
            return "tool name is in the test set"
        for message in row["messages"]:
            if message["role"] != "user":
                continue
            if question_key(message["content"]) in self.questions:
                return "question is in the test set"
            mine = _shingles(message["content"])
            shared = Counter(i for s in mine for i in self.index.get(s, ()))
            if any(n / len(mine | self.sets[i]) >= self.threshold for i, n in shared.items()):
                return "question is close to one in the test set"
        return None


def read_bfcl(paths: Iterable[Path]) -> tuple[set[str], list[str]]:
    names: set[str] = set()
    questions: list[str] = []
    for path in paths:
        for item in _read_rows(path):
            if "question" not in item:  # a function doc file from the multi-turn set
                if "name" in item:
                    names.add(item["name"])
                continue
            names |= {f["name"] for f in item.get("function", [])}
            for turn in item["question"]:
                # Most files hold a list of turns, each a list of messages; a few hold plain messages.
                messages = turn if isinstance(turn, list) else [turn]
                questions += [m["content"] if isinstance(m, dict) else str(m) for m in messages
                              if not isinstance(m, dict) or m["role"] == "user"]
    return names, questions


# --- Selection -----------------------------------------------------------------------------


def _hash(text: str, seed: int) -> int:
    return int(hashlib.sha256(f"{seed}:{text}".encode()).hexdigest()[:12], 16)


def balance(rows: list[dict[str, Any]], no_call_share: float, seed: int) -> list[dict[str, Any]]:
    """Keep every call row; keep only enough no-call rows to reach the wanted share, so the
    model doesn't learn to refuse. ToolACE and When2Call each supply up to half of them."""
    calls = [r for r in rows if r["kind"] == "call"]
    want = round(len(calls) * no_call_share / (1 - no_call_share))
    pools = {
        s: sorted((r for r in rows if r["kind"] == "no_call" and r["source"] == s), key=lambda r: _hash(r["id"], seed))
        for s in ("toolace", "when2call")
    }
    first = pools["toolace"][: want // 2]
    second = pools["when2call"][: want - len(first)]
    extra = pools["toolace"][len(first) : len(first) + want - len(first) - len(second)]
    return calls + first + second + extra


def split(rows: list[dict[str, Any]], val_share: float, seed: int) -> tuple[list, list]:
    """Split by first question, so replies from one conversation never land on both sides."""
    cut = int(val_share * 16**12)
    train = [r for r in rows if _hash(r["group"], seed) >= cut]
    val = [r for r in rows if _hash(r["group"], seed) < cut]
    return sorted(train, key=lambda r: _hash(r["id"], seed)), sorted(val, key=lambda r: _hash(r["id"], seed))


# --- Files ---------------------------------------------------------------------------------


def _read_rows(path: Path) -> Iterator[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
        yield from data if isinstance(data, list) else [data]
    except ValueError:
        for line in text.split("\n"):
            if line.strip():
                yield json.loads(line)


def fetch(repo: str, revision: str, name: str, folder: Path) -> Path:
    path = folder / repo.replace("/", "__") / revision[:12] / name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"{HUB}/datasets/{repo}/resolve/{revision}/{urllib.parse.quote(name)}"
        part = path.with_name(path.name + ".part")
        with urllib.request.urlopen(url, timeout=120) as response, part.open("wb") as out:
            while chunk := response.read(1 << 20):
                out.write(chunk)
        part.replace(path)
    return path


def bfcl_files(folder: Path) -> list[Path]:
    repo, revision = BFCL
    with urllib.request.urlopen(f"{HUB}/api/datasets/{repo}/revision/{revision}", timeout=60) as response:
        files = [s["rfilename"] for s in json.load(response)["siblings"]]
    wanted = [f for f in files if f.endswith(".json") and not f.startswith("possible_answer/")]
    return [fetch(repo, revision, f, folder) for f in wanted]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as out:
        for r in rows:
            record = {
                **{k: r[k] for k in ("id", "source", "kind")},
                "tools": json.dumps(r["tools"], ensure_ascii=False),
                "messages": json.dumps(r["messages"], ensure_ascii=False),
            }
            out.write(json.dumps(record, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--data", type=Path, default=HERE / "data", help="folder for downloads and output")
    parser.add_argument("--no-call-share", type=float, default=0.15, help="share of rows whose answer is no call")
    parser.add_argument("--val-share", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    if not 0 <= args.no_call_share < 1:
        parser.error("--no-call-share must be at least 0 and below 1")
    raw = args.data / "raw"

    names, questions = read_bfcl(bfcl_files(raw))
    leaks = LeakFilter(names, questions)
    report: dict[str, Any] = {
        "sources": {k: {"repo": v[0], "revision": v[1]} for k, v in {**SOURCES, "bfcl": BFCL}.items()},
        "test_set": {"tool_names": len(leaks.names), "questions": len(leaks.questions)},
        "settings": {"no_call_share": args.no_call_share, "val_share": args.val_share, "seed": args.seed},
    }

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source, convert in (("toolace", convert_toolace), ("when2call", convert_when2call)):
        dropped: Counter[str] = Counter()
        total = kept = 0
        for number, item in enumerate(_read_rows(fetch(*SOURCES[source], raw))):
            total += 1
            try:
                converted = convert(item)
            except Skip as reason:
                dropped[str(reason)] += 1
                continue
            # Judge the whole conversation: its last row holds every question and tool.
            leak = leaks.reason(converted[-1])
            key = json.dumps([converted[-1]["tools"], converted[-1]["messages"][0]], sort_keys=True)
            if leak or key in seen:
                dropped[f"leak: {leak}" if leak else "duplicate question and tools"] += 1
                continue
            seen.add(key)
            kept += 1
            for turn, r in enumerate(converted):
                rows.append({"id": f"{source}-{number}-{turn}", **r})
        report[source] = {"rows_read": total, "conversations_kept": kept, "dropped": dict(dropped.most_common())}

    train, val = split(balance(rows, args.no_call_share, args.seed), args.val_share, args.seed)
    for name, part in (("train", train), ("val", val)):
        write_jsonl(args.data / f"{name}.jsonl", part)
        counts = Counter(f"{r['source']}/{r['kind']}" for r in part)
        report[name] = {
            "rows": len(part),
            "by_kind": dict(sorted(counts.items())),
            "sha256": hashlib.sha256((args.data / f"{name}.jsonl").read_bytes()).hexdigest(),
        }
    (HERE / "data_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
