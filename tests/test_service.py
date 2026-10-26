"""`toolforge serve` hardening: caches, quotas, job pool, input validation, ops routes,
and the source-code audit rules (one positive + one negative case per rule)."""

from __future__ import annotations

import threading
import time

import pytest
from starlette.testclient import TestClient

from toolforge import web
from toolforge.auditor import audit_source
from toolforge.cache import BuildCache, CachingDesigner, TTLCache, content_hash
from toolforge.models import ToolPlan

# ---------------------------------------------------------------- cache


def test_ttl_cache_hits_expires_and_evicts(monkeypatch):
    c = TTLCache(max_entries=2, ttl_s=10)
    calls = []
    assert c.get_or_compute(("u", "a"), lambda: calls.append(1) or "A") == "A"
    assert c.get_or_compute(("u", "a"), lambda: calls.append(1) or "B") == "A"
    assert len(calls) == 1 and c.hits == 1 and c.misses == 1 and c.hit_ratio == 0.5
    c.get_or_compute(("u", "b"), lambda: "B")
    c.get_or_compute(("u", "c"), lambda: "C")  # evicts LRU ("a")
    assert c.get_or_compute(("u", "a"), lambda: "A2") == "A2"
    now = time.monotonic()
    monkeypatch.setattr("toolforge.cache.time.monotonic", lambda: now + 11)
    assert c.get_or_compute(("u", "a"), lambda: "A3") == "A3"  # stale never served


def test_cache_never_crosses_users():
    c = TTLCache()
    c.get_or_compute(("alice", "h"), lambda: "alice-plan")
    assert c.get_or_compute(("bob", "h"), lambda: "bob-plan") == "bob-plan"


def test_single_flight_computes_once_under_concurrency():
    c = TTLCache()
    n = []

    def slow():
        n.append(1)
        time.sleep(0.2)
        return "v"

    threads = [threading.Thread(target=c.get_or_compute, args=(("u", "k"), slow)) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(n) == 1 and c.hits == 7


def test_content_hash_is_order_independent():
    assert content_hash({"a": 1, "b": 2}) == content_hash({"b": 2, "a": 1})


class _Designer:
    def __init__(self):
        self.calls = 0

    def design(self, api, max_tools, feedback):
        self.calls += 1
        return ToolPlan(server_name="x", summary="s", tools=[])


def test_caching_designer_caches_first_round_only(petstore=None):
    from toolforge.spec_loader import load_spec

    api = load_spec("tests/fixtures/petstore.yaml") if petstore is None else petstore
    inner, cache = _Designer(), BuildCache()
    d = CachingDesigner(inner, cache, "u", "heuristic")
    p1 = d.design(api, 5, [])
    p1.tools.append("mutated")  # callers get a copy, cache is not poisoned
    assert d.design(api, 5, []).tools == []
    d.design(api, 5, ["fix it"])
    assert inner.calls == 2
    CachingDesigner(inner, cache, "other", "heuristic").design(api, 5, [])
    assert inner.calls == 3


# ---------------------------------------------------------------- quotas / jobs


def test_quota_caps_active_and_hourly():
    q = web.Quotas(per_hour=2, max_active=1)
    assert q.try_start("u") == 0
    assert q.try_start("u") == 30  # one active already
    q.finish("u")
    assert q.try_start("u") == 0
    q.finish("u")
    assert q.try_start("u") > 0  # hourly window full
    assert q.try_start("v") == 0  # other users unaffected


def test_job_manager_bounds_admission_and_drains():
    jm = web.JobManager(workers=1, max_queued=2)
    gate = threading.Event()
    run = web.Run()
    assert jm.submit(run, lambda r: gate.wait(5))
    assert jm.submit(run, lambda r: None)
    assert not jm.submit(run, lambda r: None)  # bounded
    gate.set()
    for _ in range(100):
        if jm.pending == 0:
            break
        time.sleep(0.02)
    assert jm.pending == 0
    jm.accepting = False
    assert not jm.submit(run, lambda r: None)
    jm.pool.shutdown()


# ---------------------------------------------------------------- HTTP API


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(web, "QUOTAS", web.Quotas(100, 100))
    monkeypatch.setattr(web, "JOBS", web.JobManager(1, 4))  # lifespan shuts the pool down
    with TestClient(web.app) as c:
        yield c


@pytest.mark.parametrize(
    "body,msg",
    [
        ([1], "JSON object"),
        ({}, "give a spec"),
        ({"source": "/etc/passwd"}, "http(s) URL"),
        ({"source": "x" * 3000}, "too long"),
        ({"spec_text": "a" * (2 * 1024 * 1024 + 1)}, "under"),
        ({"spec_text": "{}", "designer": "evil"}, "unknown designer"),
        ({"spec_text": "{}", "max_tools": "lots"}, "integer"),
        ({"spec_text": "{}", "max_tools": 500}, "between 1 and 50"),
    ],
)
def test_bad_input_is_rejected(client, monkeypatch, body, msg):
    monkeypatch.delenv("TOOLFORGE_ALLOW_LOCAL_FILES", raising=False)
    r = client.post("/api/runs", json=body)
    assert r.status_code == 400 and msg in r.json()["error"]


def test_non_json_body(client):
    assert client.post("/api/runs", content=b"not json").status_code == 400


def test_quota_returns_429_with_retry_after(client, monkeypatch):
    monkeypatch.setattr(web, "QUOTAS", web.Quotas(0, 5))
    r = client.post("/api/runs", json={"spec_text": "{}"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


def test_user_header_is_ignored_unless_trusted(monkeypatch):
    class R:
        headers = {"x-toolforge-user": "mallory"}
        client = type("C", (), {"host": "1.2.3.4"})()

    monkeypatch.delenv("TOOLFORGE_TRUST_USER_HEADER", raising=False)
    assert web._user(R()) == "1.2.3.4"
    monkeypatch.setenv("TOOLFORGE_TRUST_USER_HEADER", "1")
    assert web._user(R()) == "mallory"


def test_full_queue_returns_503(client, monkeypatch):
    jm = web.JobManager(1, 0)
    monkeypatch.setattr(web, "JOBS", jm)
    r = client.post("/api/runs", json={"spec_text": "{}"})
    assert r.status_code == 503 and r.headers["retry-after"] == "30"
    assert client.get("/readyz").status_code == 503
    jm.pool.shutdown()


def test_ops_routes_and_security_headers(client):
    r = client.get("/healthz", headers={"x-request-id": "abc"})
    assert r.json() == {"ok": True} and r.headers["x-request-id"] == "abc"
    for h in ("x-content-type-options", "x-frame-options", "content-security-policy"):
        assert h in r.headers
    assert client.get("/readyz").status_code == 200
    m = client.get("/metrics").text
    assert "toolforge_http_requests_total" in m and "toolforge_cache_hit_ratio" in m


def test_unknown_run_and_download_404(client):
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get("/api/runs/nope/events").status_code == 404
    assert client.post("/api/runs/nope/review", json={}).status_code == 404
    assert client.get("/api/runs/nope/files/server.py").status_code == 404


# ---------------------------------------------------------------- audit rules

RULES = [
    ("dangerous-code", "eval(x)", "int(x)"),
    ("dangerous-code", "import subprocess\nsubprocess.run(['ls'])", "sorted([1])"),
    ("tls-verification-disabled", "httpx.get(u, verify=False)", "httpx.get(u, verify=True)"),
    ("no-request-timeout", "requests.get(u)", "requests.get(u, timeout=5)"),
    ("no-request-timeout", "httpx.get(u, timeout=None)", "httpx.get(u, timeout=5)"),
    ("unchecked-redirects", "httpx.get(u, follow_redirects=True)", "httpx.get(u)"),
    ("secret-in-logs", "print(API_KEY)", "print(status)"),
    ("secret-in-logs", "logger.info(token)", "logger.info(path)"),
    ("unparseable-source", "def (", "x = 1"),
]


@pytest.mark.parametrize("check,bad,good", RULES)
def test_audit_rule_positive_and_negative(check, bad, good):
    assert check in {c for _, c, _ in audit_source(bad)}
    assert check not in {c for _, c, _ in audit_source(good)}


def test_audit_source_empty_and_dedup():
    assert audit_source("   ") == []
    assert len(audit_source("eval(a)\neval(b)")) == 1
