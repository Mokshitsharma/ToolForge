"""Spec fetching (SSRF guards, redirects, size, timeouts) and the subprocess sandbox."""

import os
import subprocess
import sys

import httpx
import pytest

from toolforge import netsafe, sandbox
from toolforge.netsafe import UnsafeURLError, check_url, fetch_text, is_public_ip


@pytest.fixture(autouse=True)
def _strict(monkeypatch):
    monkeypatch.delenv("TOOLFORGE_ALLOW_PRIVATE_NETWORK", raising=False)


@pytest.mark.parametrize(
    "ip", ["127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "::1",
           "fd00::1", "0.0.0.0", "::ffff:127.0.0.1", "224.0.0.1", "100.64.0.1"],
)
def test_non_public_addresses_are_rejected(ip):
    assert not is_public_ip(ip)


def test_public_addresses_are_accepted():
    assert is_public_ip("8.8.8.8") and is_public_ip("2606:4700:4700::1111")


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1/x", "http://169.254.169.254/latest/meta-data", "http://[::1]/", "http://localhost:8000/"],
)
def test_private_targets_are_blocked(url):
    with pytest.raises(UnsafeURLError, match="non-public"):
        check_url(url)


@pytest.mark.parametrize(
    "url,msg",
    [("file:///etc/passwd", "only http"), ("ftp://x/y", "only http"),
     ("https://user:pw@example.com/", "credentials"), ("http:///nohost", "no host")],
)
def test_bad_schemes_credentials_and_hosts(url, msg):
    with pytest.raises(UnsafeURLError, match=msg):
        check_url(url)


def test_unresolvable_host_is_an_unsafe_url():
    with pytest.raises(UnsafeURLError, match="cannot resolve"):
        check_url("http://does-not-exist.invalid/")


def test_allow_private_switch(monkeypatch):
    check_url("http://127.0.0.1/", allow_private=True)
    monkeypatch.setenv("TOOLFORGE_ALLOW_PRIVATE_NETWORK", "1")
    check_url("http://127.0.0.1/")


@pytest.fixture
def public_dns(monkeypatch):
    """Pretend *.public.test resolves to a public IP and *.lan.test to a private one."""
    def fake(host):
        return ["93.184.216.34"] if host.endswith("public.test") else ["10.0.0.5"]

    monkeypatch.setattr(netsafe, "resolve", fake)


def _transport(routes):
    def handler(request: httpx.Request) -> httpx.Response:
        return routes[str(request.url)](request)

    return httpx.MockTransport(handler)


def test_fetch_follows_safe_redirects(public_dns):
    t = _transport({
        "https://a.public.test/spec": lambda r: httpx.Response(302, headers={"Location": "https://b.public.test/v3"}),
        "https://b.public.test/v3": lambda r: httpx.Response(200, text='{"openapi": "3.0.0"}'),
    })
    assert fetch_text("https://a.public.test/spec", transport=t) == '{"openapi": "3.0.0"}'


def test_redirect_into_private_network_is_blocked(public_dns):
    t = _transport({
        "https://a.public.test/spec": lambda r: httpx.Response(302, headers={"Location": "http://admin.lan.test/"}),
    })
    with pytest.raises(UnsafeURLError, match="non-public"):
        fetch_text("https://a.public.test/spec", transport=t)


def test_redirect_count_is_capped(public_dns):
    t = _transport({"https://a.public.test/x": lambda r: httpx.Response(302, headers={"Location": "/x"})})
    with pytest.raises(UnsafeURLError, match="redirects"):
        fetch_text("https://a.public.test/x", transport=t, max_redirects=3)


def test_redirect_without_location_is_rejected(public_dns):
    t = _transport({"https://a.public.test/x": lambda r: httpx.Response(302)})
    with pytest.raises(UnsafeURLError, match="Location"):
        fetch_text("https://a.public.test/x", transport=t)


def test_size_cap_declared_and_streamed(public_dns):
    t = _transport({
        "https://a.public.test/big": lambda r: httpx.Response(200, headers={"Content-Length": "999999999"}, text="x"),
        "https://a.public.test/stream": lambda r: httpx.Response(200, content=iter([b"x" * 600, b"y" * 600])),
    })
    with pytest.raises(UnsafeURLError, match="limit"):
        fetch_text("https://a.public.test/big", transport=t, max_bytes=1000)
    with pytest.raises(UnsafeURLError, match="limit"):
        fetch_text("https://a.public.test/stream", transport=t, max_bytes=1000)


def test_http_errors_propagate(public_dns):
    t = _transport({"https://a.public.test/x": lambda r: httpx.Response(500)})
    with pytest.raises(httpx.HTTPStatusError):
        fetch_text("https://a.public.test/x", transport=t)


def test_timeouts_are_set():
    assert netsafe.TIMEOUT.connect == 10.0 and netsafe.TIMEOUT.read == 20.0


def test_load_spec_refuses_private_url():
    from toolforge.spec_loader import load_spec

    with pytest.raises(UnsafeURLError):
        load_spec("http://169.254.169.254/openapi.json")


# --- sandbox ---------------------------------------------------------------------------


def test_scrubbed_env_drops_llm_keys_and_keeps_server_vars():
    env = sandbox.scrubbed_env({
        "PATH": "/bin", "GROQ_API_KEY": "secret", "ANTHROPIC_API_KEY": "secret", "AWS_SECRET_ACCESS_KEY": "s",
        "PETSTORE_BASE_URL": "http://x", "PETSTORE_API_KEY": "k", "RANDOM_TOKEN": "t",
    })
    assert env["PATH"] == "/bin" and env["PETSTORE_BASE_URL"] == "http://x" and env["PETSTORE_API_KEY"] == "k"
    assert not {"GROQ_API_KEY", "ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY", "RANDOM_TOKEN"} & set(env)


def test_passenv_is_explicit():
    env = sandbox.scrubbed_env({"TOOLFORGE_SANDBOX_PASSENV": "MY_VAR", "MY_VAR": "1", "OTHER": "2"})
    assert env.get("MY_VAR") == "1" and "OTHER" not in env


def _run_in_sandbox(tmp_path, code, mem_mb=256, timeout=60):
    script = tmp_path / "s.py"
    script.write_text(code, encoding="utf-8")
    cmd = [sys.executable, "-I", sandbox.LAUNCHER, "--mem-mb", str(mem_mb), "--cpu-s", "30", str(script)]
    env = sandbox.scrubbed_env({**os.environ, "GROQ_API_KEY": "should-not-leak"})
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=sandbox.workdir())


def test_sandboxed_child_cannot_see_llm_keys(tmp_path):
    proc = _run_in_sandbox(tmp_path, "import os; print(os.environ.get('GROQ_API_KEY'))")
    assert proc.stdout.strip() == "None"


def test_sandbox_memory_limit_stops_runaway_allocation(tmp_path):
    proc = _run_in_sandbox(tmp_path, "x = bytearray(1024 * 1024 * 1024)\nprint('allocated')", mem_mb=200)
    assert proc.returncode != 0 and "allocated" not in proc.stdout


@pytest.mark.skipif(os.name != "nt", reason="process-count limit uses a Windows Job Object")
def test_sandbox_blocks_child_processes_on_windows(tmp_path):
    code = "import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'print(1)'])\nprint('spawned')"
    proc = _run_in_sandbox(tmp_path, code)
    assert "spawned" not in proc.stdout


@pytest.mark.skipif(os.name == "nt", reason="POSIX rlimit test runs on Linux/macOS")
def test_sandbox_posix_limits_enforced_on_linux(tmp_path):
    code = (
        "import resource\n"
        "nofile_soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)\n"
        "assert nofile_soft <= 256, f'expected <= 256, got {nofile_soft}'\n"
        "as_soft, _ = resource.getrlimit(resource.RLIMIT_AS)\n"
        "assert as_soft > 0, 'RLIMIT_AS not set'\n"
        "print('posix_limits_ok')\n"
    )
    proc = _run_in_sandbox(tmp_path, code)
    assert proc.returncode == 0
    assert "posix_limits_ok" in proc.stdout


@pytest.mark.skipif(os.name == "nt", reason="POSIX rlimit test runs on Linux/macOS")
def test_sandbox_posix_memory_limit_stops_runaway_allocation(tmp_path):
    code = "x = bytearray(1024 * 1024 * 1024)\nprint('allocated')"
    proc = _run_in_sandbox(tmp_path, code, mem_mb=200)
    assert proc.returncode != 0
    assert "allocated" not in proc.stdout


@pytest.mark.skipif(os.name == "nt", reason="POSIX rlimit test runs on Linux/macOS")
def test_sandbox_posix_process_limit_blocks_fork_bomb(tmp_path):
    code = (
        "import os\n"
        "pids = []\n"
        "try:\n"
        "    for _ in range(100):\n"
        "        pid = os.fork()\n"
        "        if pid == 0:\n"
        "            os._exit(0)\n"
        "        pids.append(pid)\n"
        "except (BlockingIOError, OSError):\n"
        "    print('fork_blocked')\n"
        "for p in pids:\n"
        "    try: os.waitpid(p, 0)\n"
        "    except OSError: pass\n"
    )
    proc = _run_in_sandbox(tmp_path, code)
    assert "fork_blocked" in proc.stdout or proc.returncode != 0


def test_sandbox_probe_reports_a_broken_server(tmp_path):
    bad = tmp_path / "server.py"
    bad.write_text("raise SystemExit('nope')\n", encoding="utf-8")
    assert sandbox.run_probe(str(bad)).returncode != 0
