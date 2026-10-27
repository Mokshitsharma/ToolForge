"""Security auditor for MCP servers.

Works on any stdio MCP server (not just ToolForge output): it inspects the tool list
over the protocol and, when the source is available, the code itself. Rules are
deterministic so the audit is repeatable and can't be talked out of a finding.
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import ipaddress
import json
import os
import re
import subprocess
import sys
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

# Calls that let a server run arbitrary code or deserialize untrusted data.
DANGEROUS_CALLS = {
    "eval", "exec", "compile", "__import__", "os.system", "os.popen", "os.exec",
    "subprocess.run", "subprocess.call", "subprocess.check_call", "subprocess.check_output",
    "subprocess.Popen", "pickle.loads", "pickle.load", "marshal.loads", "yaml.load",
    "yaml.unsafe_load", "shelve.open",
}
HTTP_CALLS = {"get", "post", "put", "patch", "delete", "head", "request"}
DYNAMIC_IMPORTS = {"importlib.import_module", "importlib.__import__", "imp.load_source", "runpy.run_path", "runpy.run_module"}
MAX_TOOLS = 50  # more than this bloats every agent's context and hurts tool choice
SECRET_NAME = re.compile(r"(api_?key|token|secret|password|passwd|credential)", re.I)


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        inner = _dotted(node.value)
        return f"{inner}.{node.attr}" if inner else node.attr
    return ""


def _names_in(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | {
        n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)
    }


def audit_source(source: str) -> list[tuple[str, str, str]]:
    """Code rules on server source: (severity, check, detail). Unparseable source is
    itself a finding, since nothing else about it can be checked."""
    if not source.strip():
        return []
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [("medium", "unparseable-source", f"source does not parse: {exc.msg}")]
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(sev: str, check: str, detail: str) -> None:
        if (check, detail) not in seen:
            seen.add((check, detail))
            out.append((sev, check, detail))

    for node in ast.walk(tree):
        if isinstance(node, ast.Return) and node.value is not None and _dotted(node.value) == "os.environ":
            add("high", "env-exposure", "returns os.environ (every secret in it) to the caller")
        if not isinstance(node, ast.Call):
            continue
        name = _dotted(node.func)
        if name in DANGEROUS_CALLS or name.startswith(("subprocess.", "os.exec", "os.spawn")):
            add("high", "dangerous-code", f"calls {name}() - servers must not run code or shell commands")
        kws = {k.arg: k.value for k in node.keywords if k.arg}
        if name in DYNAMIC_IMPORTS:
            add("high", "dynamic-import", f"calls {name}() - servers must not load code chosen at runtime")
        shell = kws.get("shell")
        if isinstance(shell, ast.Constant) and shell.value is True:
            add("high", "shell-true", f"{name or 'call'}(shell=True) runs a shell command line")
        if any(_dotted(a) in {"os.environ", "os.environ.items", "os.environ.copy"} or (
            isinstance(a, ast.Call) and _dotted(a.func) in {"dict", "os.environ.copy", "os.environ.items"}
            and any(_dotted(x) == "os.environ" for x in a.args)
        ) for a in node.args) and name not in {"os.environ.get", "os.getenv", "dict"}:
            add("high", "env-exposure", f"{name}() receives the whole environment (every secret in it)")
        verify = kws.get("verify")
        if isinstance(verify, ast.Constant) and verify.value is False:
            add("high", "tls-verification-disabled", f"{name or 'call'}(verify=False) accepts any certificate")
        timeout = kws.get("timeout")
        if isinstance(timeout, ast.Constant) and timeout.value is None:
            add("medium", "no-request-timeout", f"{name}(timeout=None) can hang forever")
        root, _, attr = name.rpartition(".")
        if root == "requests" and attr in HTTP_CALLS and "timeout" not in kws:
            add("medium", "no-request-timeout", f"{name}() without a timeout can hang forever")
        for key in ("follow_redirects", "allow_redirects"):
            val = kws.get(key)
            if isinstance(val, ast.Constant) and val.value is True:
                add("low", "unchecked-redirects", f"{key}=True lets the API redirect requests (and credentials) to any host")
        if name in {"print", "logging.info", "logging.debug", "logging.warning", "logging.error"} or (
            attr in {"info", "debug", "warning", "error", "exception", "critical"} and "log" in root.lower()
        ):
            leaked = sorted(n for n in set().union(*(_names_in(a) for a in node.args)) if SECRET_NAME.search(n)) if node.args else []
            if leaked:
                add("medium", "secret-in-logs", f"{name}() logs {', '.join(leaked)}")
    return out


def _private_host(url: str) -> str:
    m = re.match(r"https?://\[?([^/:\]]+)", url)
    if not m:
        return ""
    host = m.group(1)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host if host.endswith((".internal", ".local", ".localhost")) else ""
    return host if not ip.is_global and not ip.is_loopback else ""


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

    for severity, check, detail in audit_source(source):
        add(severity, check, detail)

    base = re.search(r"BASE_URL\s*=.*?['\"](https?://[^'\"]+)['\"]", source)
    private = _private_host(base.group(1)) if base else ""
    if private:
        add("medium", "private-base-url", f"default base URL targets a private address ({private})")

    m = re.search(r"BASE_URL\s*=.*?['\"](http://[^'\"]+)['\"]", source)
    if m and not re.match(r"http://(localhost|127\.0\.0\.1)", m.group(1)):
        add("medium", "insecure-transport", f"default base URL uses plain HTTP: {m.group(1)}")

    names = [str(t.get("name", "")) for t in tools]
    folded: dict[str, str] = {}
    for n in names:
        key = unicodedata.normalize("NFKC", n).casefold()
        if key in folded:
            add("medium", "tool-name-collision", f"{n!r} collides with {folded[key]!r}; clients may call the wrong tool", n)
        folded.setdefault(key, n)
        if not n.isascii():
            add("medium", "non-ascii-tool-name", "non-ASCII characters in a tool name can impersonate another tool", n)
    if len(tools) > MAX_TOOLS:
        add("low", "too-many-tools", f"{len(tools)} tools (limit {MAX_TOOLS}) bloats every agent's context")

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
        hidden = _hidden_chars(desc + name)
        if hidden:
            add("high", "hidden-characters", f"invisible characters {', '.join(hidden)}", name)

        if not ann.get("readOnlyHint"):
            writes += 1
        if ann.get("destructiveHint"):
            add("medium", "destructive-tool", "deletes or overwrites data; require human approval", name)
        if "readOnlyHint" not in ann and "destructiveHint" not in ann:
            add("low", "missing-annotations", "no read-only/destructive hints for clients", name)

        for param, pschema in props.items():
            pdesc = str((pschema or {}).get("description", "")) if isinstance(pschema, dict) else ""
            if any(re.search(pat, pdesc, re.I) for pat in INJECTION_PATTERNS):
                add("high", "param-injection", f"description of param {param!r} tries to instruct the agent", name)
            if _hidden_chars(pdesc + param):
                add("high", "hidden-characters", f"invisible characters in param {param!r}", name)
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


_BANDIT_SEVERITY = {"HIGH": "high", "MEDIUM": "medium", "LOW": "low"}


def bandit_findings(server_py: str, timeout: float = 120) -> list[AuditFinding]:
    """Run bandit (if installed) on a server file; each issue becomes a finding named
    `bandit-<test id>`. Skipped with TOOLFORGE_BANDIT=0 or when bandit is missing."""
    if os.environ.get("TOOLFORGE_BANDIT", "1") == "0" or importlib.util.find_spec("bandit") is None:
        return []
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-m", "bandit", "-q", "-f", "json", str(server_py)],
            capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
        )
        results = json.loads(proc.stdout or "{}").get("results", [])
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return [AuditFinding(severity="low", check="bandit-not-run", detail="bandit did not finish")]
    return [
        AuditFinding(
            severity=_BANDIT_SEVERITY.get(r.get("issue_severity", ""), "low"),  # type: ignore[arg-type]
            check=f"bandit-{r.get('test_id', '?')}",
            detail=f"line {r.get('line_number')}: {str(r.get('issue_text', ''))[:200]}",
        )
        for r in results
    ]


def audit_server(target: str) -> AuditReport:
    """Audit a server file (`server.py`) or any stdio server command line."""
    tools = asyncio.run(_fetch_tools(target))
    source = ""
    if target.endswith(".py") and Path(target).exists():
        source = Path(target).read_text(encoding="utf-8", errors="replace")
    report = audit_tools(tools, source)
    if source:
        extra = bandit_findings(target)
        if extra:
            findings = report.findings + extra
            order = {"high": 0, "medium": 1, "low": 2}
            findings.sort(key=lambda f: (order[f.severity], f.check, f.tool))
            score = max(0, 100 - sum(_PENALTY[f.severity] for f in findings))
            report = AuditReport(score=score, findings=findings, tools=report.tools)
    return report
