"""Run generated (untrusted) servers in a constrained child process.

Used by the validate and test stages and by `toolforge audit`:
  * the child starts with `python -I` (no PYTHONPATH, no user site, no cwd imports);
  * it gets a scrubbed environment: ToolForge's own LLM keys never reach it;
  * resource limits are applied inside the child (see _sandbox_launch.py);
  * it runs in a fresh temporary working directory;
  * the caller enforces a wall-clock timeout.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

LAUNCHER = str(Path(__file__).with_name("_sandbox_launch.py"))
MEM_MB = int(os.environ.get("TOOLFORGE_SANDBOX_MEM_MB", "512"))
CPU_S = int(os.environ.get("TOOLFORGE_SANDBOX_CPU_S", "120"))
PASSENV = "TOOLFORGE_SANDBOX_PASSENV"  # comma-separated extra variable names

# Needed for Python, sockets, TLS and proxies to work at all.
_BASE_ALLOW = {
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP",
    "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "LANG",
    "LC_ALL", "LC_CTYPE", "PYTHONIOENCODING", "PYTHONUTF8", "SSL_CERT_FILE",
    "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "no_proxy", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
}
# Generated servers read <NAME>_BASE_URL / _API_KEY / _ALLOWED_HOSTS / _TIMEOUT ...
_SERVER_VAR = re.compile(r"^[A-Z][A-Z0-9_]*_(BASE_URL|API_KEY|ALLOWED_HOSTS|TIMEOUT_S|CACHE_TTL_S|MAX_RETRIES)$")
# ...but never ToolForge's own provider credentials.
_DENY = {
    "GROQ_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY", "SERPER_API_KEY",
}


def scrubbed_env(source: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if source is None else source)
    extra = {n.strip() for n in env.get(PASSENV, "").split(",") if n.strip()}
    out = {}
    for name, value in env.items():
        upper = name.upper()
        if upper in _DENY and name not in extra:
            continue
        if upper in _BASE_ALLOW or name in _BASE_ALLOW or _SERVER_VAR.match(name) or name in extra:
            out[name] = value
    out["PYTHONIOENCODING"] = "utf-8"
    return out


def python_command(server_py: str, *, probe: bool = False) -> list[str]:
    cmd = [sys.executable, "-I", LAUNCHER, "--mem-mb", str(MEM_MB), "--cpu-s", str(CPU_S)]
    if probe:
        cmd.append("--probe")
    return cmd + [str(Path(server_py).resolve())]


def workdir() -> str:
    return tempfile.mkdtemp(prefix="toolforge-sandbox-")


def run_probe(server_py: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    """Import the server in the sandbox and print its tool list (JSON on the last line)."""
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        python_command(server_py, probe=True),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=scrubbed_env(),
        cwd=workdir(),
        encoding="utf-8",
        errors="replace",
    )
