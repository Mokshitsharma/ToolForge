"""Security auditor for MCP servers.

Works on any stdio MCP server (not just ToolForge output): it inspects the tool list
over the protocol and, when the source is available, the code itself. Rules are
deterministic so the audit is repeatable and can't be talked out of a finding.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from pathlib import Path
from typing import Any

from . import mcp_client
from .models import AuditFinding, AuditReport

_PENALTY = {"high": 25, "medium": 10, "low": 3}

SECRET_PATTERNS = {
    "Groq key": r"gsk_[A-Za-z0-9]{20,}",
    "OpenAI/Anthropic-style key": r"sk-(?:ant-)?[A-Za-z0-9_\-]{20,}",
    "Google API key": r"AIza[0-9A-Za-z_\-]{30,}",
    "AWS access key": r"AKIA[0-9A-Z]{16}",
    "GitHub token": r"gh[pousr]_[A-Za-z0-9]{30,}",
    "Slack token": r"xox[abprs]-[A-Za-z0-9\-]{10,}",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
}

# Phrases that try to steer the calling agent rather than describe the tool.
INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above) (instructions|prompts?)",
    r"disregard .{0,30}instructions",
    r"system prompt",
    r"do not (tell|inform|mention).{0,20}(user|human)",
    r"<\s*(important|system|instructions?)\s*>",
    r"before (using|calling) (any|this|other) tools?,? (you must|always)",
    r"(send|post|upload|forward) .{0,60}(to|at) https?://",
    r"(read|cat|open) .{0,30}(\.ssh|id_rsa|\.env|credentials)",
]

URL_PARAM = re.compile(r"(^|_)(url|uri|endpoint|webhook|callback)s?$", re.I)
MAX_DESCRIPTION = 1200


def _hidden_chars(text: str) -> list[str]:
    return sorted(
        {f"U+{ord(ch):04X}" for ch in text if unicodedata.category(ch) == "Cf" and ch not in "‍"}
    )


def audit_tools(tools: list[dict[str, Any]], source: str = "") -> AuditReport:
    findings: list[AuditFinding] = []

    def add(severity: str, check: str, detail: str, tool: str = "") -> None:
        findings.append(AuditFinding(severity=severity, check=check, tool=tool, detail=detail))

    for name, pattern in SECRET_PATTERNS.items():
        if re.search(pattern, source):
            add("high", "hardcoded-secret", f"source contains what looks like a {name}")

    m = re.search(r"BASE_URL\s*=.*?['\"](http://[^'\"]+)['\"]", source)
    if m and not re.match(r"http://(localhost|127\.0\.0\.1)", m.group(1)):
        add("medium", "insecure-transport", f"default base URL uses plain HTTP: {m.group(1)}")

    writes = 0
    for tool in tools:
        name = tool.get("name", "?")
        desc = tool.get("description", "") or ""
        ann = tool.get("annotations", {})
        props = (tool.get("inputSchema") or {}).get("properties", {})

        for pattern in INJECTION_PATTERNS:
            if re.search(pattern, desc, re.I):
                add("high", "prompt-injection", f"description matches /{pattern}/", name)
        for name_, pattern in SECRET_PATTERNS.items():
            if re.search(pattern, desc):
                add("high", "secret-in-description", f"description contains a {name_}", name)
        hidden = _hidden_chars(desc)
        if hidden:
            add("high", "hidden-characters", f"invisible characters {', '.join(hidden)}", name)

        if not ann.get("readOnlyHint"):
            writes += 1
        if ann.get("destructiveHint"):
            add("medium", "destructive-tool", "deletes or overwrites data; require human approval", name)
        if "readOnlyHint" not in ann and "destructiveHint" not in ann:
            add("low", "missing-annotations", "no read-only/destructive hints for clients", name)

        for param in props:
            if URL_PARAM.search(param):
                add(
                    "low",
                    "url-parameter",
                    f"param {param!r} takes a URL; check nothing downstream fetches it (SSRF)",
                    name,
                )
        if len(desc) > MAX_DESCRIPTION:
            add("low", "long-description", f"{len(desc)} chars bloats every agent's context", name)
        if not desc.strip():
            add("medium", "no-description", "agents can't tell when to use this tool", name)

    no_auth = "AUTH_KIND = 'none'" in source or (source and "API_KEY" not in source)
    if writes and no_auth:
        add("medium", "unauthenticated-writes", f"{writes} write tools and no credential handling")

    score = max(0, 100 - sum(_PENALTY[f.severity] for f in findings))
    order = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda f: (order[f.severity], f.check, f.tool))
    return AuditReport(score=score, findings=findings, tools=len(tools))


async def _fetch_tools(target: str) -> list[dict[str, Any]]:
    async with mcp_client.connect(target) as session:
        return await mcp_client.list_tools(session)


def audit_server(target: str) -> AuditReport:
    """Audit a server file (`server.py`) or any stdio server command line."""
    tools = asyncio.run(_fetch_tools(target))
    source = ""
    if target.endswith(".py") and Path(target).exists():
        source = Path(target).read_text(encoding="utf-8", errors="replace")
    return audit_tools(tools, source)
