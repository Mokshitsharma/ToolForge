"""Smoke-test a generated server: it must compile, import, and expose exactly the
planned tools with the planned required arguments.

The server is loaded in a separate Python process so a broken or hostile build can't
touch ToolForge's own process.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from .models import ApiSpec, ToolPlan, ValidationReport

_PROBE = """
import asyncio, importlib.util, json, sys
spec = importlib.util.spec_from_file_location("generated_server", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
tools = mod.mcp.list_tools()
if asyncio.iscoroutine(tools):
    tools = asyncio.run(tools)
# Use the protocol's wire format (camelCase), which is stable across SDK versions.
wire = [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]
print(json.dumps([
    {"name": w["name"], "required": w.get("inputSchema", {}).get("required", []),
     "read_only": bool(w.get("annotations", {}).get("readOnlyHint"))}
    for w in wire
]))
"""


def validate_server(server_py: Path, plan: ToolPlan, api: ApiSpec) -> ValidationReport:
    source = server_py.read_text(encoding="utf-8")
    try:
        compile(source, str(server_py), "exec")
    except SyntaxError as exc:
        return ValidationReport(ok=False, errors=[f"syntax error: {exc}"])

    try:
        proc = subprocess.run(
            [sys.executable, "-c", _PROBE, str(server_py)],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        return ValidationReport(ok=False, errors=["server took over 60s to import"])
    if proc.returncode != 0:
        return ValidationReport(ok=False, errors=[f"server failed to load:\n{proc.stderr[-2000:]}"])

    found = {t["name"]: t for t in json.loads(proc.stdout.strip().splitlines()[-1])}
    errors: list[str] = []
    for tool in plan.tools:
        got = found.get(tool.name)
        if got is None:
            errors.append(f"tool {tool.name!r} is missing from the server")
            continue
        ep = api.endpoint(tool.op_key)
        n_required = sum(1 for p in ep.params if p.required and p.name in tool.params)  # type: ignore[union-attr]
        if len(got["required"]) != n_required:
            errors.append(
                f"tool {tool.name!r}: expected {n_required} required args, got {len(got['required'])}"
            )
        if got["read_only"] != ep.read_only:  # type: ignore[union-attr]
            errors.append(f"tool {tool.name!r}: readOnlyHint does not match {ep.method}")  # type: ignore[union-attr]
    extra = set(found) - {t.name for t in plan.tools}
    if extra:
        errors.append(f"unplanned tools on the server: {sorted(extra)}")
    return ValidationReport(ok=not errors, errors=errors, tools_found=sorted(found))
