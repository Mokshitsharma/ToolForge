"""Smoke-test a generated server: it must compile, import, and expose exactly the
planned tools with the planned required arguments.

The server is loaded in a sandboxed child process (isolated mode, scrubbed environment,
resource limits; see sandbox.py) so a broken or hostile build can't touch ToolForge's
own process or its API keys.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from . import sandbox
from .models import ApiSpec, ToolPlan, ValidationReport


def validate_server(server_py: Path, plan: ToolPlan, api: ApiSpec) -> ValidationReport:
    source = server_py.read_text(encoding="utf-8")
    try:
        compile(source, str(server_py), "exec")
    except SyntaxError as exc:
        return ValidationReport(ok=False, errors=[f"syntax error: {exc}"])

    try:
        proc = sandbox.run_probe(str(server_py), timeout=60)
    except subprocess.TimeoutExpired:
        return ValidationReport(ok=False, errors=["server took over 60s to import"])
    if proc.returncode != 0:
        return ValidationReport(ok=False, errors=[f"server failed to load:\n{proc.stderr[-2000:]}"])

    try:
        found = {t["name"]: t for t in json.loads(proc.stdout.strip().splitlines()[-1])}
    except (ValueError, IndexError, KeyError, TypeError):
        return ValidationReport(ok=False, errors=["server printed no readable tool list"])
    errors: list[str] = []
    for tool in plan.tools:
        got = found.get(tool.name)
        if got is None:
            errors.append(f"tool {tool.name!r} is missing from the server")
            continue
        ep = api.endpoint(tool.op_key)
        if ep is None:
            errors.append(f"tool {tool.name!r}: op_key {tool.op_key!r} is not in the spec")
            continue
        n_required = sum(1 for p in ep.params if p.required and p.name in tool.params)
        if len(got["required"]) != n_required:
            errors.append(
                f"tool {tool.name!r}: expected {n_required} required args, got {len(got['required'])}"
            )
        if got["read_only"] != ep.read_only:
            errors.append(f"tool {tool.name!r}: readOnlyHint does not match {ep.method}")
    extra = set(found) - {t.name for t in plan.tools}
    if extra:
        errors.append(f"unplanned tools on the server: {sorted(extra)}")
    return ValidationReport(ok=not errors, errors=errors, tools_found=sorted(found))
