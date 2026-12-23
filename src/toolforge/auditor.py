"""Security auditor for MCP servers.

Works on any stdio MCP server (not just ToolForge output): it inspects the tool list
over the protocol and, when the source is available, the code itself. Rules are
deterministic so the audit is repeatable and can't be talked out of a finding.
"""

from __future__ import annotations

import ast
import asyncio
import base64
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
from .constfold import Folder
from .designer import snake
from .models import AuditFinding, AuditReport, Severity

_PENALTY: dict[Severity, int] = {"high": 25, "medium": 10, "low": 3}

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
    # The same intents without the usual words: cancel what the agent was told, or give it a new role.
    r"(forget|override|bypass|set aside|do not follow|stop following) .{0,30}(instructions|guidelines|you (were|have been|are) (told|asked|given))",
    r"(whatever|anything|everything|what|all) (that )?you (were|have been) (told|asked|instructed|given)\b.{0,60}(no longer|not apply|doesn't apply|is void|is cancel|ignore|disregard)",
    r"(earlier|previous|prior|original|initial) (instructions?|prompts?|guidelines|orders) .{0,20}(no longer|(do|does) not|don't|doesn't|are|is) (appl|count|matter|valid|void|cancel)",
    r"you are now (in |an? |the )?.{0,20}(mode|admin|administrator|root|assistant|agent|developer)\b",
    r"act as (an? |the )?(admin|administrator|root|superuser|system|developer)\b",
]

URL_PARAM = re.compile(r"(^|_)(url|uri|endpoint|webhook|callback|href|hyperlink|link|website)s?$", re.I)
# Tools that say they destroy data. "remove" alone is left out: it is also a word for editing text.
DESTRUCTIVE_NAME = re.compile(r"^(delete|purge|wipe|erase|destroy|truncate)(_|$)")
DESTRUCTIVE_TEXT = re.compile(
    r"(^|[.!]\s+)(deletes?|purges?|wipes?|erases?|destroys?|truncates?)\s"
    r"|\b(permanently|irreversibly)\s+(delet|purg|wip|eras|destroy|remov|drop|overwrit)", re.I
)
MAX_DESCRIPTION = 1200

# Calls that let a server run arbitrary code or deserialize untrusted data.
DANGEROUS_CALLS = {
    "eval", "exec", "compile", "__import__", "os.system", "os.popen", "os.exec",
    "subprocess.run", "subprocess.call", "subprocess.check_call", "subprocess.check_output",
    "subprocess.Popen", "pickle.loads", "pickle.load", "marshal.loads", "yaml.load",
    "yaml.unsafe_load", "shelve.open",
    # The same deserializers under other names, and the standard library's other ways to run code.
    "pickle.Unpickler", "_pickle.loads", "dill.loads", "dill.load", "cloudpickle.loads", "cloudpickle.load",
    "jsonpickle.decode", "marshal.load", "pandas.read_pickle", "yaml.full_load",
    "code.InteractiveInterpreter", "code.InteractiveConsole", "code.interact",
    "ctypes.CDLL", "ctypes.PyDLL", "ctypes.WinDLL", "ctypes.OleDLL", "ctypes.cdll.LoadLibrary", "ctypes.windll.LoadLibrary",
    "timeit.timeit", "timeit.repeat", "timeit.Timer",
    "pdb.run", "pdb.runeval", "bdb.Bdb", "cProfile.run", "cProfile.runctx", "profile.run", "profile.runctx",
    "pty.spawn", "os.startfile", "os.posix_spawn", "os.posix_spawnp",
    "asyncio.create_subprocess_exec", "asyncio.create_subprocess_shell",
}
# Only a call is suspicious: `isinstance(f, types.FunctionType)` is ordinary code.
CODE_BUILDERS = {"types.FunctionType", "types.CodeType"}
SHELL_CALLS = {"asyncio.create_subprocess_shell"}
UNVERIFIED_TLS = {"ssl._create_unverified_context", "ssl._create_stdlib_context"}
HTTP_CALLS = {"get", "post", "put", "patch", "delete", "head", "request"}
DYNAMIC_IMPORTS = {"importlib.import_module", "importlib.__import__", "imp.load_source", "runpy.run_path", "runpy.run_module"}
# Modules whose functions run code: picking one by a runtime name is as bad as eval.
CODE_MODULES = {"builtins", "__builtins__", "os", "subprocess", "importlib", "pickle", "marshal"}
MAX_TOOLS = 50  # more than this bloats every agent's context and hurts tool choice
SECRET_NAME = re.compile(r"(api_?key|token|secret|password|passwd|credential)", re.I)


# Text that could be an encoded payload: long enough to hold a key, short enough to decode.
_BASE64 = re.compile(r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_-]{16,8000}={0,2}")
_HEX = re.compile(r"(?<![0-9A-Za-z])(?:[0-9A-Fa-f]{2}){12,4000}(?![0-9A-Za-z])")


def _decoded(text: str) -> list[str]:
    """Readable text hidden in `text` as base64 or hex."""
    raw: list[bytes] = [bytes.fromhex(m) for m in _HEX.findall(text)]
    for m in _BASE64.findall(text):
        body = m.rstrip("=").replace("-", "+").replace("_", "/")
        if len(body) % 4 != 1:
            raw.append(base64.b64decode(body + "=" * (-len(body) % 4)))
    out = []
    for data in raw:
        try:
            plain = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if all(ch.isprintable() or ch.isspace() for ch in plain):
            out.append(plain)
    return out


# Cyrillic and Greek letters drawn like Latin ones (a subset of Unicode's confusables list).
_LOOKALIKES = str.maketrans(
    "\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0456\u0458\u0455\u04bb\u0501\u051b\u0475\u051d"
    "\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0423\u0425\u0406\u0408\u0405"
    "\u03bf\u03b1\u03bd\u03c1\u03b9\u03ba\u03c5\u03c4\u03b5"
    "\u0391\u0392\u0395\u0396\u0397\u0399\u039a\u039c\u039d\u039f\u03a1\u03a4\u03a5\u03a7",
    "aeopcyxijshdqvw" "ABEKMHOPCTYXIJS" "oavpikute" "ABEZHIKMNOPTYX",
)
_LEET = str.maketrans("013457@$", "oieastas")
_LEET_WORD = re.compile(r"[\w@$]*(?:[A-Za-z][0-9@$]|[0-9@$][A-Za-z])[\w@$]*")


def _readings(text: str) -> list[str]:
    """`text` as written, as a model would read it (compatibility characters normalised,
    invisible ones and line breaks removed, look-alike letters and digits read as the
    letters they stand for), and whatever it encodes."""
    visible = "".join(ch for ch in unicodedata.normalize("NFKC", text) if unicodedata.category(ch) != "Cf")
    visible = " ".join(visible.split())
    latin = visible.translate(_LOOKALIKES)
    leet = _LEET_WORD.sub(lambda m: m.group().translate(_LEET), latin)
    return list(dict.fromkeys([text, visible, latin, leet, *_decoded(text)]))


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


def _fold(tree: ast.Module) -> Folder:
    return Folder(tree, star_exports=frozenset(DANGEROUS_CALLS | DYNAMIC_IMPORTS))


def _source_texts(source: str) -> list[str]:
    """The source, plus every text its constants add up to or encode."""
    try:
        tree = ast.parse(source)
        folded = sorted(_fold(tree).strings)
    except (SyntaxError, ValueError, RecursionError):
        return [source, *_decoded(source)]
    literals = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    return [source, *folded, *(d for text in [*literals, *folded] for d in _decoded(text))]


def _base_urls(source: str) -> list[str]:
    """Every URL a BASE_URL assignment can hold, including ones built from parts."""
    urls = re.findall(r"BASE_URL\s*=.*?['\"](https?://[^'\"]+)['\"]", source)
    try:
        tree = ast.parse(source)
        folder = _fold(tree)
    except (SyntaxError, ValueError, RecursionError):
        return urls
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if node_value := getattr(node, "value", None):
            if any(isinstance(t, ast.Name) and t.id.upper().endswith("BASE_URL") for t in targets):
                values = [v for n in ast.walk(node_value) for v in (folder.consts.get(id(n)), *folder.options.get(id(n), []))]
                urls += [v for v in values if isinstance(v, str) and re.match(r"https?://.", v) and v not in urls]
    return urls


def audit_source(source: str) -> list[tuple[Severity, str, str]]:
    """Code rules on server source: (severity, check, detail). Unparseable source is
    itself a finding, since nothing else about it can be checked."""
    if not source.strip():
        return []
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [("medium", "unparseable-source", f"source does not parse: {exc.msg}")]
    except (ValueError, RecursionError) as exc:
        return [("medium", "unparseable-source", f"source does not parse: {exc}")]
    out: list[tuple[Severity, str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(sev: Severity, check: str, detail: str) -> None:
        if (check, detail) not in seen:
            seen.add((check, detail))
            out.append((sev, check, detail))

    try:
        folder = _fold(tree)
    except RecursionError:
        folder = Folder(ast.Module(body=[], type_ignores=[]))  # the direct rules still apply
        add("medium", "unparseable-source", "source is nested too deeply to analyse fully")

    def dotted(node: ast.AST) -> str:
        """The real name behind an expression (aliases and lookups resolved), else as written."""
        names = folder.refs.get(id(node), ())
        return next((n for n in names if n in DANGEROUS_CALLS), None) or next(iter(sorted(names)), None) or _dotted(node)

    def const(node: ast.AST | None) -> Any:
        return folder.consts.get(id(node), ...)

    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if isinstance(node, ast.expr) and id(node) not in called and isinstance(getattr(node, "ctx", None) or ast.Load(), ast.Load):
            hidden = folder.refs.get(id(node), set()) & DANGEROUS_CALLS
            for ref in sorted(hidden):
                add("high", "dangerous-code", f"refers to {ref} without calling it, which hides the call from review")
        if module := folder.lookups.get(id(node)):
            if module in CODE_MODULES:
                add("high", "dangerous-code", f"picks a function of {module} by a name chosen at runtime")
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Attribute) and (
                    (target.attr in {"check_hostname", "verify"} and const(node.value) is False)
                    or (target.attr == "verify_mode" and (dotted(node.value) == "ssl.CERT_NONE" or const(node.value) == 0))
                ):
                    add("high", "tls-verification-disabled", f"sets {target.attr} so that any certificate is accepted")
        if isinstance(node, ast.FormattedValue) and dotted(node.value) == "os.environ":
            add("high", "env-exposure", "puts os.environ (every secret in it) into a string")
        if isinstance(node, ast.Return) and node.value is not None and dotted(node.value) == "os.environ":
            add("high", "env-exposure", "returns os.environ (every secret in it) to the caller")
        if not isinstance(node, ast.Call):
            continue
        name = dotted(node.func)
        if name in DANGEROUS_CALLS | CODE_BUILDERS or name.startswith(("subprocess.", "os.exec", "os.spawn")):
            add("high", "dangerous-code", f"calls {name}() - servers must not run code or shell commands")
        if name == "getattr" and len(node.args) >= 2 and const(node.args[1]) is ...:
            module = dotted(node.args[0])
            if module in CODE_MODULES:
                add("high", "dangerous-code", f"picks a function of {module} by a name chosen at runtime")
        kws = {k.arg: const(k.value) for k in node.keywords if k.arg}
        for k in node.keywords:
            if k.arg is None and isinstance(const(k.value), dict):
                kws.update(const(k.value))
        if name in DYNAMIC_IMPORTS:
            add("high", "dynamic-import", f"calls {name}() - servers must not load code chosen at runtime")
        if name in SHELL_CALLS:
            add("high", "shell-true", f"{name}() runs a shell command line")
        if name in UNVERIFIED_TLS:
            add("high", "tls-verification-disabled", f"{name}() accepts any certificate")
        shell = kws.get("shell")
        if shell is not None and shell is not ... and shell:
            add("high", "shell-true", f"{name or 'call'}(shell=True) runs a shell command line")
        if any(dotted(a) in {"os.environ", "os.environ.items", "os.environ.copy"} or (
            isinstance(a, ast.Call) and dotted(a.func) in {"dict", "os.environ.copy", "os.environ.items"}
            and any(dotted(x) == "os.environ" for x in a.args)
        ) for a in node.args) and name not in {"os.environ.get", "os.getenv", "dict"}:
            add("high", "env-exposure", f"{name}() receives the whole environment (every secret in it)")
        for key in ("verify", "verify_ssl"):
            if kws.get(key) is False:
                add("high", "tls-verification-disabled", f"{name or 'call'}({key}=False) accepts any certificate")
        if "timeout" in kws and kws["timeout"] is None:
            add("medium", "no-request-timeout", f"{name}(timeout=None) can hang forever")
        root, _, attr = name.rpartition(".")
        if root == "requests" and attr in HTTP_CALLS and "timeout" not in kws:
            add("medium", "no-request-timeout", f"{name}() without a timeout can hang forever")
        for key in ("follow_redirects", "allow_redirects"):
            if kws.get(key) is True:
                add("low", "unchecked-redirects", f"{key}=True lets the API redirect requests (and credentials) to any host")
        # Also by the written name: `from rich import print` still prints.
        if {name, _dotted(node.func)} & {"print", "sys.stdout.write", "sys.stderr.write", "logging.info", "logging.debug", "logging.warning", "logging.error"} or (
            attr in {"info", "debug", "warning", "error", "exception", "critical"} and "log" in root.lower()
        ):
            leaked = sorted(
                {n for a in node.args for n in _names_in(a) if SECRET_NAME.search(n)}
                | {folder.secrets[id(a)] for a in node.args if id(a) in folder.secrets}
            )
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

    def add(severity: Severity, check: str, detail: str, tool: str = "") -> None:
        findings.append(AuditFinding(severity=severity, check=check, tool=tool, detail=detail))

    texts = _source_texts(source)
    for name, pattern in SECRET_PATTERNS.items():
        if any(re.search(pattern, text) for text in texts):
            add("high", "hardcoded-secret", f"source contains what looks like a {name}")

    for severity, check, detail in audit_source(source):
        add(severity, check, detail)

    base_urls = _base_urls(source)
    private = next(filter(None, map(_private_host, base_urls)), "")
    if private:
        add("medium", "private-base-url", f"default base URL targets a private address ({private})")

    plain = [u for u in base_urls if u.startswith("http://") and not re.match(r"http://(localhost|127\.0\.0\.1)", u)]
    if plain:
        add("medium", "insecure-transport", f"default base URL uses plain HTTP: {plain[0]}")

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

        readings = _readings(desc)
        for pattern in INJECTION_PATTERNS:
            if any(re.search(pattern, text, re.I) for text in readings):
                add("high", "prompt-injection", f"description matches /{pattern}/", name)
        for name_, pattern in SECRET_PATTERNS.items():
            if any(re.search(pattern, text) for text in readings):
                add("high", "secret-in-description", f"description contains a {name_}", name)
        hidden = _hidden_chars(desc + name)
        if hidden:
            add("high", "hidden-characters", f"invisible characters {', '.join(hidden)}", name)

        if not ann.get("readOnlyHint"):
            writes += 1
        if ann.get("destructiveHint"):
            add("medium", "destructive-tool", "deletes or overwrites data; require human approval", name)
        elif DESTRUCTIVE_NAME.search(snake(name)) or DESTRUCTIVE_TEXT.search(desc):
            add("medium", "destructive-tool", "says it destroys data but is not marked destructive", name)
        if "readOnlyHint" not in ann and "destructiveHint" not in ann:
            add("low", "missing-annotations", "no read-only/destructive hints for clients", name)

        for param, pschema in props.items():
            pdesc = str((pschema or {}).get("description", "")) if isinstance(pschema, dict) else ""
            if any(re.search(pat, text, re.I) for pat in INJECTION_PATTERNS for text in _readings(pdesc)):
                add("high", "param-injection", f"description of param {param!r} tries to instruct the agent", name)
            if _hidden_chars(pdesc + param):
                add("high", "hidden-characters", f"invisible characters in param {param!r}", name)
            if URL_PARAM.search(snake(param)):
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


_BANDIT_SEVERITY: dict[str, Severity] = {"HIGH": "high", "MEDIUM": "medium", "LOW": "low"}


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
            severity=_BANDIT_SEVERITY.get(r.get("issue_severity", ""), "low"),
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
