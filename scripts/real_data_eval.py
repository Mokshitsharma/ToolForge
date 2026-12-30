"""Test ToolForge on APIs.guru specs it has never seen. Rules and results: docs/REAL_DATA_EVAL.md.

    python -m scripts.real_data_eval sample <openapi-directory>          # draw the 140 specs (fixed seed)
    python -m scripts.real_data_eval build  <openapi-directory> dev      # generate, start, list tools
    python -m scripts.real_data_eval plan   <openapi-directory> dev      # choose live calls, no network
    python -m scripts.real_data_eval live   <openapi-directory> dev      # make them (GET only)
    python -m scripts.real_data_eval report dev                          # counts and intervals

Offline heuristic designer, no LLM. The final split refuses to run twice unless --again is given.
Live calls go through the generated server; `_live_guard.py` inside its process refuses anything but
GET, spaces requests one second apart and stops after five per API.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import ipaddress
import json
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from scripts.stats import clopper_pearson, cluster_bootstrap  # noqa: E402
from toolforge import mcp_client  # noqa: E402
from toolforge.designer import HeuristicDesigner  # noqa: E402
from toolforge.graph import build_graph, root_error  # noqa: E402

SEED = 20261230
SPLITS = {"dev": 40, "final": 100}
MAX_TOOLS = 12  # the CLI default
MAX_CALLS = 5
BUILD_TIMEOUT_S = 120  # a build that hangs is a failed build
SAMPLE = ROOT / "benchmarks" / "real_data" / "sample.json"
OUT = ROOT / "results" / "real_data"
SERVERS = ROOT / "generated" / "real_data"  # git-ignored
GUARD = ROOT / "scripts" / "_live_guard.py"
# Providers of every API this repository already used: spec cache, examples and live coverage.
USED = {
    "xkcd.com", "nasa.gov", "exchangerate-api.com", "apis.guru", "nytimes.com", "medium.com", "1password.com",
    "1password.local", "swagger.io", "tvmaze.com", "httpbin.org", "circleci.com", "listennotes.com", "spotify.com",
    "vimeo.com", "bitbucket.org", "trello.com", "slack.com", "stripe.com", "pokeapi.co", "jikan.moe",
    "frankfurter.app", "frankfurter.dev", "spaceflightnewsapi.net", "disease.sh", "weather.gov", "gbif.org",
    "openlibrary.org",
}
METHODS = ("get", "post", "put", "patch", "delete")
_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def read_yaml(path: Path) -> Any:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)  # noqa: S506 - a safe loader


# --- sample ---------------------------------------------------------------------------


def _natural(text: str) -> list[Any]:
    return [(1, int(t), "") if t.isdigit() else (0, 0, t) for t in re.split(r"(\d+)", text)]


def _describe(job: tuple[str, str]) -> dict[str, Any]:
    root, rel = job
    path = Path(root) / rel
    raw = path.read_bytes()
    try:
        doc = read_yaml(path)
        version = str(doc.get("openapi") or doc.get("swagger"))
        ops = sum(m in item for item in (doc.get("paths") or {}).values() if isinstance(item, dict) for m in METHODS)
    except Exception:  # keep unreadable specs in the draw: they are part of the test
        text = raw.decode("utf-8", "replace")
        version = "2.0" if path.name.startswith("swagger") else "3.0"
        ops = len(re.findall(r"^    (?:get|post|put|patch|delete):", text, re.M))
    return {
        "path": rel, "openapi": version, "operations": ops, "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "stratum": f"{'2.0' if version.startswith('2') else '3.x'}/"
                   f"{'small' if ops <= 10 else 'medium' if ops <= 50 else 'large'}",
    }


def sample(directory: Path) -> None:
    apis = directory / "APIs"
    groups: dict[str, dict[tuple[str, ...], list[Path]]] = defaultdict(lambda: defaultdict(list))
    for path in sorted(apis.rglob("*.yaml")):
        parts = path.relative_to(apis).parts
        if parts[0] not in USED:
            groups[parts[0]][parts[1:-2]].append(path)
    rng = random.Random(SEED)
    picked = []
    for provider in sorted(groups):  # one API per provider, its latest version
        service = rng.choice(sorted(groups[provider]))
        latest = max(groups[provider][service], key=lambda p: _natural(p.parent.name))
        picked.append((str(directory), str(latest.relative_to(directory))))
    with ProcessPoolExecutor() as pool:
        rows = list(pool.map(_describe, picked, chunksize=8))
    strata: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        strata[row["stratum"]].append(row)
    for members in strata.values():
        rng.shuffle(members)
    # Round-robin over the strata, so each gets an equal share until it runs out.
    order: list[dict[str, Any]] = []
    while len(order) < sum(SPLITS.values()):
        order += [members.pop() for _, members in sorted(strata.items()) if members]
    order = order[: sum(SPLITS.values())]
    # Deal each stratum out 2 dev : 5 final.
    by_stratum: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in order:
        by_stratum[row["stratum"]].append(row)
    dealt = [(i / len(m), row) for _, m in sorted(by_stratum.items()) for i, row in enumerate(m)]
    dealt.sort(key=lambda pair: pair[0])
    splits = {"dev": [r for _, r in dealt[: SPLITS["dev"]]], "final": [r for _, r in dealt[SPLITS["dev"]:]]}
    commit = subprocess.run(["git", "-C", str(directory), "rev-parse", "HEAD"], capture_output=True, text=True,
                            check=True).stdout.strip()
    SAMPLE.parent.mkdir(parents=True, exist_ok=True)
    SAMPLE.write_text(json.dumps({
        "source": "https://github.com/APIs-guru/openapi-directory", "commit": commit, "seed": SEED,
        "population": {"providers_after_exclusion": len(groups), "excluded_providers": sorted(USED),
                       "strata": dict(sorted(Counter(r["stratum"] for r in rows).items()))},
        **{k: sorted(v, key=lambda r: r["path"]) for k, v in splits.items()},
    }, indent=1) + "\n", encoding="utf-8")
    print("population", dict(sorted(Counter(r["stratum"] for r in rows).items())))
    for name, members in splits.items():
        print(name, len(members), dict(sorted(Counter(r["stratum"] for r in members).items())),
              dict(Counter(r["openapi"] for r in members)))


def specs(directory: Path, split: str) -> list[dict[str, Any]]:
    rows = json.loads(SAMPLE.read_text(encoding="utf-8"))[split]
    for row in rows:
        if hashlib.sha256((directory / row["path"]).read_bytes()).hexdigest() != row["sha256"]:
            raise SystemExit(f"{row['path']} differs from the sampled file; check out the pinned commit")
    return rows


def server_dir(split: str, rel: str) -> Path:
    return SERVERS / split / re.sub(r"[^A-Za-z0-9.]+", "_", rel)


def save(split: str, name: str, data: Any, again: bool) -> None:
    path = OUT / f"{split}_{name}.json"
    if split == "final" and path.exists() and not again:
        raise SystemExit(f"{path} exists: the final split runs once (--again to override)")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


# --- build: does the server start and list its tools? -----------------------------------


async def _list(server: str) -> list[str]:
    async with asyncio.timeout(90):
        async with mcp_client.connect(server) as session:
            return [t["name"] for t in await mcp_client.list_tools(session)]


def _timed_out(*_: Any) -> None:
    raise TimeoutError(f"no result after {BUILD_TIMEOUT_S} s")


def _build(job: tuple[str, str, str]) -> dict[str, Any]:
    directory, split, rel = job
    if hasattr(signal, "SIGALRM"):
        signal.signal(signal.SIGALRM, _timed_out)
        signal.alarm(BUILD_TIMEOUT_S)
    out = server_dir(split, rel)
    row: dict[str, Any] = {"path": rel, "ok": False}
    start = time.perf_counter()
    try:
        state = build_graph(HeuristicDesigner()).invoke(
            {"source": str(Path(directory) / rel), "out_dir": str(out), "max_tools": MAX_TOOLS, "auto_approve": True},
            {"configurable": {"thread_id": rel}},
        )
        planned = [t["name"] for t in (state.get("plan") or {}).get("tools", [])]
        row["base_url"] = state["api"]["base_url"]
        if state["status"] != "built":
            row["stage"] = "validate" if state.get("report") else "plan"
            row["error"] = "; ".join((state.get("report") or {}).get("errors") or state.get("feedback") or [])[-600:]
        else:
            listed = asyncio.run(_list(str(out / "server.py")))
            row.update(tools=len(listed), ok=bool(listed) and sorted(listed) == sorted(planned))
            if not row["ok"]:
                row.update(stage="start", error=f"listed {len(listed)} of {len(planned)} planned tools")
    except BaseException as exc:
        row.update(stage="read_spec" if not out.exists() else "start", error=root_error(exc))
    if hasattr(signal, "SIGALRM"):
        signal.alarm(0)
    row["seconds"] = round(time.perf_counter() - start, 1)
    return row


def build(directory: Path, split: str, again: bool) -> None:
    if split == "final" and (OUT / "final_build.json").exists() and not again:
        raise SystemExit("final_build.json exists: the final split runs once (--again to override)")
    shutil.rmtree(SERVERS / split, ignore_errors=True)
    jobs = [(str(directory), split, r["path"]) for r in specs(directory, split)]
    with ProcessPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(_build, jobs))
    save(split, "build", {"mode": "offline heuristic designer (no LLM)", "max_tools": MAX_TOOLS, "specs": rows}, again)
    print(f"{sum(r['ok'] for r in rows)}/{len(rows)} servers start and list their tools")
    for r in rows:
        if not r["ok"]:
            print(f"  {r['path']}: {r['stage']}: {r['error'][:300]}")


# --- plan: which live calls? Read from the raw spec, not from ToolForge's parser --------

SECRET = re.compile(r"key|token|auth|secret|passw|session|signature|client.?id|app.?id|user.?name|login|credential", re.I)
KEY_TEXT = re.compile(r"api[ _-]?key|access[ _-]?token|bearer|oauth|authenticat|client[ _-]?secret|x-rapidapi", re.I)
UNSAFE = re.compile(r"^(delete|remove|logout|logoff|send|create|update|cancel|reset|revoke|add|set|insert|purge|"
                    r"unsubscribe|subscribe|register|login|signin|authorize|oauth\d*|trigger|execute|start|stop)$", re.I)


def deref(node: Any, doc: Any) -> Any:
    for _ in range(20):
        if not isinstance(node, dict) or not isinstance(node.get("$ref"), str):
            return node
        target = doc
        for part in node["$ref"].removeprefix("#/").split("/"):
            part = unquote(part).replace("~1", "/").replace("~0", "~")
            target = target.get(part) if isinstance(target, dict) else None
        node = target
    return node


def given_value(param: dict[str, Any], doc: Any) -> Any:
    """A value the spec itself gives for this parameter; None if it gives none."""
    schema = deref(param.get("schema"), doc) or {}
    if not isinstance(schema, dict):
        schema = {}
    items = deref(schema.get("items") or param.get("items"), doc) or {}
    examples = param.get("examples")
    first = next(iter(examples.values()), None) if isinstance(examples, dict) else None
    first = deref(first, doc)
    options = [param.get("example"), first.get("value") if isinstance(first, dict) else None, param.get("x-example"),
               schema.get("example"), param.get("default"), schema.get("default"),
               *(param.get("enum") or [])[:1], *(schema.get("enum") or [])[:1]]
    options += [[v] for v in (items.get("example"), *(items.get("enum") or [])[:1]) if v is not None]
    return next((v for v in options if v not in (None, "", [])), None)


def base_of(doc: dict[str, Any]) -> str:
    if "swagger" in doc:
        schemes = doc.get("schemes") or ["https"]
        return f"{'https' if 'https' in schemes else schemes[0]}://{doc.get('host', '')}{doc.get('basePath') or ''}".rstrip("/")
    server = (doc.get("servers") or [{}])[0]
    url = str(server.get("url", ""))
    for name, var in (server.get("variables") or {}).items():
        url = url.replace("{" + name + "}", str(var.get("default", "")))
    return url.rstrip("/")


def host_problem(base: str) -> str:
    parts = urlsplit(base)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or "." not in host or "{" in host:
        return "no public server address in the spec"
    try:
        if not ipaddress.ip_address(host).is_global:
            return "no public server address in the spec"
    except ValueError:
        pass
    if host.endswith((".local", ".example", ".test", ".internal", ".localhost", "example.com", "example.org")):
        return "no public server address in the spec"
    return ""


def why_not(op: dict[str, Any], path: str, params: list[dict[str, Any]], doc: dict[str, Any]) -> str:
    schemes = doc.get("securityDefinitions") or (doc.get("components") or {}).get("securitySchemes")
    security = op.get("security", doc.get("security"))
    # No key needed: said outright, or the spec describes no login of any kind.
    if security and {} not in security:
        return "needs a key or login"
    if security is None and schemes:
        return "needs a key or login"
    if any(SECRET.search(str(p.get("name"))) for p in params if p.get("required")):
        return "needs a key or login"
    # The spec describes no login, but its text or this operation shows there is one.
    text = f"{(doc.get('info') or {}).get('description', '')} {op.get('description', '')} {op.get('summary', '')}"
    if security is None and (
        KEY_TEXT.search(text) or {"401", "403"} & set(map(str, op.get("responses") or {}))
        or any(KEY_TEXT.search(str(p.get("name"))) or str(p.get("name")).lower() == "authorization" for p in params)
    ):
        return "text or responses show a key is needed"
    words = re.split(r"[/_.\-{}]+", re.sub(r"([a-z])([A-Z])", r"\1_\2", path))
    if any(UNSAFE.match(w) for w in words):
        return "GET that may change data"
    if any(p.get("in") == "cookie" and p.get("required") for p in params):
        return "needs a cookie"
    needed = [p for p in params if p.get("required") or p.get("in") == "path"]
    if any(given_value(p, doc) is None for p in needed):
        return "required input has no example in the spec"
    return ""


def plan(directory: Path, split: str, again: bool) -> None:
    built = {r["path"]: r for r in json.loads((OUT / f"{split}_build.json").read_text(encoding="utf-8"))["specs"]}
    skipped: Counter[str] = Counter()
    apis = []
    for row in specs(directory, split):
        rel = row["path"]
        if not built[rel]["ok"]:
            skipped["(API) server was not built"] += 1
            continue
        doc = read_yaml(directory / rel)
        base = base_of(doc)
        tools = json.loads((server_dir(split, rel) / "toolplan.json").read_text(encoding="utf-8"))["tools"]
        calls = []
        used: dict[str, int] = {}
        ops = {}  # op_key as ToolForge numbers them -> (path, operation)
        for path, item in (doc.get("paths") or {}).items():
            item = deref(item, doc)
            if not isinstance(item, dict):
                continue
            for method in METHODS:
                op = item.get(method)
                if not isinstance(op, dict):
                    continue
                key = str(op.get("operationId") or "").strip()
                if not key:
                    key = f"{method}_{re.sub(r'[^a-zA-Z0-9]+', '_', path).strip('_') or 'root'}".lower()
                used[key] = used.get(key, 0) + 1
                if used[key] > 1:
                    key = f"{key}_{used[key]}"
                ops[key] = (method, path, op, item)
        for tool in tools:
            if tool["op_key"] not in ops:
                skipped["(tool) not matched to the spec"] += 1
                continue
            method, path, op, item = ops[tool["op_key"]]
            if method != "get":
                skipped["(tool) not GET"] += 1
                continue
            merged = {(p.get("name"), p.get("in")): p for p in (deref(x, doc) for x in item.get("parameters") or [])
                      if isinstance(p, dict)}
            merged.update({(p.get("name"), p.get("in")): p for p in (deref(x, doc) for x in op.get("parameters") or [])
                           if isinstance(p, dict)})
            params = list(merged.values())
            reason = why_not(op, path, params, doc) or host_problem(base)
            if reason:
                skipped[f"(tool) {reason}"] += 1
                continue
            values = [{"name": p["name"], "in": p["in"], "value": given_value(p, doc)}
                      for p in params if p.get("required") or p.get("in") == "path"]
            url = base + re.sub(r"\{([^{}]+)\}", lambda m, v=values: next(
                (quote(str(x["value"]), safe="") for x in v if x["in"] == "path" and x["name"] == m[1]), m[0]), path)
            ok = next((v for k, v in (op.get("responses") or {}).items() if str(k).startswith("2")), None)
            ok = deref(ok, doc) or {}
            schema = ok.get("schema") or next((m.get("schema") for m in (ok.get("content") or {}).values()
                                               if isinstance(m, dict)), None)
            schema = deref(schema, doc) or {}
            calls.append({"tool": tool["name"], "values": values, "url": url,
                          "type": schema.get("type") if isinstance(schema.get("type"), str) else None,
                          "properties": sorted(map(str, schema.get("properties") or {}))})
        if len(calls) > MAX_CALLS:
            skipped["(tool) callable, over the limit of 5 per API"] += len(calls) - MAX_CALLS
        if calls:
            apis.append({"path": rel, "base_url": base, "host": urlsplit(base).hostname, "calls": calls[:MAX_CALLS]})
    save(split, "live_plan", {"skipped": dict(skipped.most_common()), "apis": apis}, again)
    print(f"{len(apis)} APIs, {sum(len(a['calls']) for a in apis)} calls; skipped {dict(skipped.most_common())}")
    print("hosts:", " ".join(sorted({a["host"] for a in apis})))
    print("plain http:", [a["host"] for a in apis if a["base_url"].startswith("http://")])


# --- live -------------------------------------------------------------------------------


def _coerce(value: Any, schema: dict[str, Any]) -> Any:
    """Examples are often written as text; send the type the tool asks for."""
    kinds = {schema.get("type"), *(s.get("type") for s in schema.get("anyOf", []))}
    try:
        if "integer" in kinds:
            return int(value)
        if "number" in kinds:
            return float(value)
    except (TypeError, ValueError):
        return value
    if "array" in kinds and not isinstance(value, list):
        return str(value).split(",")
    if "string" in kinds and not isinstance(value, str):
        return str(value).lower() if isinstance(value, bool) else str(value)
    return value


def _shape_ok(text: str, call: dict[str, Any], body: str) -> bool:
    """Does the answer look like what the spec promises (and not, say, a parked domain's page)?
    `body` is how the HTTP body started; `text` is what the tool returned."""
    head = body.lstrip("\ufeff \r\n\t")
    if not head or head[:200].lower().startswith(("<!doctype html", "<html")):
        return False
    if call["type"] == "array":
        return head[0] == "["
    if call["type"] == "object":
        return head[0] == "{" and (not call["properties"] or any(json.dumps(p)[1:-1] in text for p in call["properties"]))
    return True


def _read_log(log: Path) -> list[dict[str, Any]]:
    """Requests in order, each with the start of its body."""
    out: list[dict[str, Any]] = []
    for line in log.read_text(encoding="utf-8").splitlines() if log.exists() else []:
        entry = json.loads(line)
        if "url" in entry:
            out.append(entry)
        else:
            out[-1].update(entry)
    return out


def _same_url(sent: str, call: dict[str, Any]) -> bool:
    a, b = urlsplit(sent), urlsplit(call["url"])
    names = {v["name"] for v in call["values"] if v["in"] == "query"}
    return (a.scheme, a.hostname, unquote(a.path).rstrip("/")) == (b.scheme, b.hostname, unquote(b.path).rstrip("/")) \
        and {k.removesuffix("[]") for k, _ in parse_qsl(a.query, keep_blank_values=True)} >= {n.removesuffix("[]") for n in names}


def _cause(row: dict[str, Any], call: dict[str, Any]) -> str:
    log = row["requests"]
    if row["ok"] and row["shape_ok"]:
        return "pass"
    if not log:
        return "toolforge: no request was sent"
    if not _same_url(log[0]["url"], call):
        return "toolforge: wrong request"
    last = log[-1]
    if "error" in last:
        if last["error"].startswith("ProxyError: 403"):
            return "not made: host blocked by this machine's network"
        return "dead: no connection"
    status = last["status"]
    if status >= 500:
        return "dead: HTTP 5xx"
    if status in (401, 403):
        return "api: refuses without a key (401/403)"
    if status == 429:
        return "api: rate limit (429)"
    if status in (404, 410):
        return "api: not found (404/410)"
    if status >= 400:
        return "api: rejects the spec's own example (4xx)"
    if 300 <= status < 400:
        return "toolforge: redirect to another host refused"
    if not row["ok"]:
        return "toolforge: answer not returned"
    return "api: answer does not match the spec"


async def _drive(server: Path, calls: list[dict[str, Any]], log: Path) -> list[dict[str, Any]]:
    rows = []
    command = shlex.join([sys.executable, "-I", str(GUARD), str(server.resolve()), str(log), str(MAX_CALLS)])
    async with mcp_client.connect(command) as session:
        tools = {t["name"]: t for t in await mcp_client.list_tools(session)}
        for call in calls:
            before = len(_read_log(log))
            if before >= MAX_CALLS:
                rows.append({"tool": call["tool"], "cause": "not made: request limit used up by redirects"})
                continue
            props = tools[call["tool"]]["inputSchema"].get("properties", {})
            args, missing = {}, []
            for v in call["values"]:
                ident = re.sub(r"[^a-z0-9]", "", str(v["name"]).lower())
                name = next((k for k in props if re.sub(r"[^a-z0-9]", "", k.lower()) == ident), None)
                if name is None:
                    missing.append(v["name"])
                else:
                    args[name] = _coerce(v["value"], props[name])
            start = time.perf_counter()
            try:
                ok, text = await mcp_client.call_tool(session, call["tool"], args)
            except Exception as exc:
                ok, text = False, root_error(exc)
            sent = _read_log(log)[before:]
            row = {"tool": call["tool"], "args": args, "missing_args": missing, "ok": ok,
                   "shape_ok": ok and bool(sent) and _shape_ok(text, call, sent[-1].get("body_start", "")), "requests": sent,
                   "seconds": round(time.perf_counter() - start, 1), "answer": text[:300]}
            row["cause"] = "not made: request limit used up by redirects" if "request limit" in text else _cause(row, call)
            rows.append(row)
            if row["cause"].startswith("api: rate limit"):
                break
    return rows


def _live(job: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    split, api = job
    if api["calls"][0]["url"].startswith("http://") and os.environ.get("HTTPS_PROXY") and not os.environ.get("HTTP_PROXY"):
        cause = "not made: plain HTTP cannot leave this machine"
        return {"path": api["path"], "host": api["host"], "dead": False,
                "calls": [{"tool": c["tool"], "cause": cause} for c in api["calls"]]}
    log = Path(tempfile.mkdtemp(prefix="toolforge-live-")) / "requests.jsonl"
    try:
        rows = asyncio.run(_drive(server_dir(split, api["path"]) / "server.py", api["calls"], log))
    except BaseException as exc:
        rows = [{"tool": c["tool"], "cause": "toolforge: server failed", "answer": root_error(exc)} for c in api["calls"]]
    made = [r for r in rows if not r["cause"].startswith("not made")]
    # Dead API: nothing answered, or every address in the spec is gone.
    gone = ("dead:", "api: not found")
    page = [r for r in made if r["cause"] == "api: answer does not match the spec" and re.match(r"(?i)\s*<(!doctype )?html", r["requests"][-1].get("body_start", ""))]
    dead = bool(made) and all(r["cause"].startswith(gone) or r in page for r in made)
    return {"path": api["path"], "host": api["host"], "dead": dead, "calls": rows}


def live(split: str, again: bool) -> None:
    if split == "final" and (OUT / "final_live.json").exists() and not again:
        raise SystemExit("final_live.json exists: the final split runs once (--again to override)")
    apis = json.loads((OUT / f"{split}_live_plan.json").read_text(encoding="utf-8"))["apis"]
    hosts = [a["host"] for a in apis]
    if len(set(hosts)) != len(hosts):
        raise SystemExit("two APIs share a host; they would break the one-request-a-second limit")
    with ThreadPoolExecutor(max_workers=6) as pool:  # different hosts, so the limit still holds for each
        rows = list(pool.map(_live, [(split, a) for a in apis]))
    save(split, "live", {"run_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "apis": rows}, again)
    report(split)


# --- report -----------------------------------------------------------------------------


def _line(label: str, k: int, n: int) -> dict[str, Any]:
    ci = clopper_pearson(k, n)
    text = f"{k}/{n} = {k / n:.1%} (95% interval {ci['ci_low']:.1%} to {ci['ci_high']:.1%})" if n else "0/0"
    print(f"{label}: {text}")
    return {"passed": k, "total": n, "rate": ci["value"], "ci_low": ci["ci_low"], "ci_high": ci["ci_high"]}


def report(split: str) -> None:
    summary: dict[str, Any] = {}
    rows = json.loads((OUT / f"{split}_build.json").read_text(encoding="utf-8"))["specs"]
    summary["servers"] = _line("servers that start and list tools", sum(r["ok"] for r in rows), len(rows))
    strata = {r["path"]: r["stratum"] for r in json.loads(SAMPLE.read_text(encoding="utf-8"))[split]}
    summary["by_stratum"] = {}
    for s in sorted(set(strata.values())):
        part = [r for r in rows if strata[r["path"]] == s]
        summary["by_stratum"][s] = _line(f"  {s}", sum(r["ok"] for r in part), len(part))
    path = OUT / f"{split}_live.json"
    if path.exists():
        apis = json.loads(path.read_text(encoding="utf-8"))["apis"]
        for label, chosen in (("all live calls", apis), ("without dead APIs", [a for a in apis if not a["dead"]])):
            made = {a["path"]: [float(c["cause"] == "pass") for c in a["calls"]
                                if not c["cause"].startswith("not made")] for a in chosen}
            flat = [x for v in made.values() for x in v]
            summary[label] = _line(label, int(sum(flat)), len(flat))
            boot = cluster_bootstrap(made)
            if boot["value"] is not None:
                print(f"   resampling whole APIs: {boot['ci_low']:.1%} to {boot['ci_high']:.1%}, {boot['clusters']} APIs")
                summary[label]["cluster_ci"] = [boot["ci_low"], boot["ci_high"]]
                summary[label]["apis"] = boot["clusters"]
        summary["causes"] = dict(Counter(c["cause"] for a in apis for c in a["calls"]).most_common())
        summary["dead_apis"] = [a["host"] for a in apis if a["dead"]]
        print("causes:", json.dumps(summary["causes"], indent=1))
        print("dead:", summary["dead_apis"])
    (OUT / f"{split}_summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["sample", "build", "plan", "live", "report"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--again", action="store_true")
    a = ap.parse_args()
    if a.step == "sample":
        sample(Path(a.args[0]).resolve())
    elif a.step == "report":
        report(a.args[0])
    elif a.step == "live":
        live(a.args[-1], a.again)
    else:
        {"build": build, "plan": plan}[a.step](Path(a.args[0]).resolve(), a.args[1], a.again)


if __name__ == "__main__":
    main()
