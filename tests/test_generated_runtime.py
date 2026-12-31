"""Behaviour of the HTTP runtime every generated server carries, against the local mock
API: host allowlist, redirects, size caps, timeouts, retries, Retry-After, circuit
breaker, ETag/TTL cache, pagination and credential redaction."""

import ast
import time
from pathlib import Path

import pytest

from toolforge.codegen import render_server
from toolforge.designer import HeuristicDesigner
from toolforge.spec_loader import load_spec

PETSTORE = str(Path(__file__).parent / "fixtures" / "petstore.yaml")
KEY = "test-key-" + "k" * 24


@pytest.fixture
def load(monkeypatch):
    def _load(base_url, **env):
        monkeypatch.setenv("PETSTORE_BASE_URL", base_url)
        for k, v in env.items():
            monkeypatch.setenv(f"PETSTORE_{k}", v)
        api = load_spec(PETSTORE)
        code = render_server(HeuristicDesigner().design(api, 12, []), api)
        ns: dict = {"__name__": "generated_server"}
        exec(compile(code, "server.py", "exec"), ns)  # noqa: S102 - our own template
        ns["MAX_RETRY_WAIT_S"] = 0.01  # keep tests fast; backoff itself is tested below
        return ns

    return _load


def test_get_returns_json_and_sends_header_credential(load, mock_api):
    mock_api.route("GET", "/pets", lambda r: (200, {}, [{"id": 1}]))
    ns = load(mock_api.url, API_KEY=KEY)
    assert ns["list_pets"]() == [{"id": 1}]
    assert mock_api.hits("GET", "/pets")[0].headers["x-api-key"] == KEY


def test_redirect_to_another_host_is_blocked(load, mock_api):
    mock_api.route("GET", "/pets", lambda r: (302, {"Location": "http://evil.example.com/steal"}, None))
    out = load(mock_api.url, API_KEY=KEY)["_request"]("GET", "/pets")
    assert out["error"].startswith("blocked: host not allowed")


@pytest.mark.parametrize("base_url", ["unset", "/api/2"])
def test_a_spec_without_a_server_address_says_what_to_set(load, base_url):
    assert "BASE_URL" in load(base_url)["_request"]("GET", "/pets")["error"]


def test_redirect_on_same_host_is_followed(load, mock_api):
    mock_api.route("GET", "/old", lambda r: (301, {"Location": "/pets"}, None))
    mock_api.route("GET", "/pets", lambda r: (200, {}, {"ok": True}))
    assert load(mock_api.url)["_request"]("GET", "/old") == {"ok": True}


def test_redirect_loops_are_capped(load, mock_api):
    mock_api.route("GET", "/loop", lambda r: (302, {"Location": "/loop"}, None))
    assert "too many redirects" in load(mock_api.url)["_request"]("GET", "/loop")["error"]


def test_extra_allowed_hosts_come_from_env(load, mock_api):
    ns = load("https://api.example.com", ALLOWED_HOSTS="127.0.0.1, other.example.com")
    assert ns["_host_allowed"](mock_api.url + "/x")
    assert ns["_host_allowed"]("https://other.example.com/")
    assert not ns["_host_allowed"]("https://evil.example.com/")
    assert not ns["_host_allowed"]("file:///etc/passwd")


def test_first_part_of_an_oversized_response_is_returned_with_a_note(load, mock_api):
    mock_api.route("GET", "/big", lambda r: (200, {}, b"first" + KEY.encode() + b"x" * 2_100_000))
    ns = load(mock_api.url, API_KEY=KEY)
    for _ in range(2):  # an incomplete answer is never cached
        out = ns["_request"]("GET", "/big")
        assert out["truncated"] is True and "error" not in out
        assert out["preview"].startswith("first***xxx") and len(out["preview"]) == 20_000
        assert "larger than 2000000 bytes" in out["note"] and "incomplete" in out["note"]
    assert len(mock_api.hits("GET", "/big")) == 2


def test_oversized_error_page_is_still_an_error(load, mock_api):
    mock_api.route("GET", "/big", lambda r: (404, {}, b"x" * 2_100_000))
    assert load(mock_api.url)["_request"]("GET", "/big")["error"] == "HTTP 404"


def test_long_json_is_truncated_for_the_agent(load, mock_api):
    mock_api.route("GET", "/long", lambda r: (200, {}, ["y" * 100] * 500))
    out = load(mock_api.url)["_request"]("GET", "/long")
    assert out["truncated"] is True and len(out["preview"]) == 20_000


def test_timeout_is_enforced(load, mock_api):
    def slow(r):
        time.sleep(3)
        return 200, {}, {}

    mock_api.route("GET", "/slow", slow)
    ns = load(mock_api.url, TIMEOUT_S="0.3", MAX_RETRIES="0")
    out = ns["_request"]("GET", "/slow")
    # A ReadTimeout proves the 0.3 s limit fired before the 3 s response arrived; a
    # wall-clock bound would only measure how loaded the test machine is.
    assert "ReadTimeout" in out["error"]


def test_get_retries_on_503_then_succeeds(load, mock_api):
    calls = iter([(503, {"Retry-After": "0"}, {}), (503, {}, {}), (200, {}, {"ok": 1})])
    mock_api.route("GET", "/flaky", lambda r: next(calls))
    assert load(mock_api.url)["_request"]("GET", "/flaky") == {"ok": 1}
    assert len(mock_api.hits("GET", "/flaky")) == 3


def test_writes_are_never_retried(load, mock_api):
    mock_api.route("POST", "/pets", lambda r: (503, {}, {"busy": True}))
    out = load(mock_api.url)["_request"]("POST", "/pets", json={"name": "x"})
    assert out["error"] == "HTTP 503" and len(mock_api.hits("POST", "/pets")) == 1


def test_retry_after_and_backoff_are_bounded(load, mock_api):
    ns = load(mock_api.url)
    ns["MAX_RETRY_WAIT_S"] = 10.0
    assert ns["_backoff"](0, "3") == 3.0
    assert ns["_backoff"](0, "999") == 10.0
    assert all(0.25 <= ns["_backoff"](0, None) <= 0.5 for _ in range(50))  # jittered
    assert ns["_backoff"](10, "soon") == pytest.approx(10.0, rel=0.5)  # bad header -> capped backoff


def test_circuit_breaker_opens_after_repeated_failures(load, mock_api):
    mock_api.route("GET", "/down", lambda r: (500, {}, {}))
    ns = load(mock_api.url, MAX_RETRIES="0")
    for _ in range(5):
        assert ns["_request"]("GET", "/down")["error"] == "HTTP 500"
    assert "circuit open" in ns["_request"]("GET", "/down")["error"]
    assert len(mock_api.hits("GET", "/down")) == 5
    ns["_breaker"]["open_until"] = 0.0  # cooldown over: requests flow again
    ns["_request"]("GET", "/down")
    assert len(mock_api.hits("GET", "/down")) == 6


def test_fresh_cache_hit_skips_the_network_and_etag_revalidates(load, mock_api):
    def handler(r):
        if r.headers.get("if-none-match") == '"v1"':
            return 304, {"ETag": '"v1"'}, b""
        return 200, {"ETag": '"v1"'}, {"n": 1}

    mock_api.route("GET", "/pets", handler)
    ns = load(mock_api.url, CACHE_TTL_S="60")
    assert ns["_request"]("GET", "/pets") == {"n": 1}
    assert ns["_request"]("GET", "/pets") == {"n": 1}
    assert len(mock_api.hits("GET", "/pets")) == 1  # second call served from cache
    key = next(iter(ns["_cache"]))
    ns["_cache"][key] = (0.0, *ns["_cache"][key][1:])  # expire it
    assert ns["_request"]("GET", "/pets") == {"n": 1}
    assert mock_api.hits("GET", "/pets")[-1].headers["if-none-match"] == '"v1"'


def test_cache_is_keyed_by_params_and_skips_writes(load, mock_api):
    mock_api.route("GET", "/pets", lambda r: (200, {}, {"q": r.query.get("limit")}))
    mock_api.route("POST", "/pets", lambda r: (201, {}, {"made": True}))
    ns = load(mock_api.url)
    assert ns["_request"]("GET", "/pets", params={"limit": 1}) == {"q": "1"}
    assert ns["_request"]("GET", "/pets", params={"limit": 2}) == {"q": "2"}
    ns["_request"]("POST", "/pets", json={})
    ns["_request"]("POST", "/pets", json={})
    assert len(mock_api.hits("POST", "/pets")) == 2


def test_cache_is_bounded(load, mock_api):
    mock_api.route("GET", "/pets", lambda r: (200, {}, {}))
    ns = load(mock_api.url)
    ns["CACHE_MAX_ENTRIES"] = 3
    for i in range(6):
        ns["_request"]("GET", "/pets", params={"i": i})
    assert len(ns["_cache"]) == 3


def test_pagination_link_header_is_surfaced(load, mock_api):
    link = '<http://127.0.0.1/pets?page=2&per_page=10>; rel="next", <http://x/?page=9>; rel="last"'
    mock_api.route("GET", "/pets", lambda r: (200, {"Link": link}, [1]))
    out = load(mock_api.url)["_request"]("GET", "/pets")
    assert out == {"data": [1], "next_page_params": {"page": "2", "per_page": "10"}}


def test_credential_is_redacted_from_errors_and_bodies(load, mock_api):
    mock_api.route("GET", "/echo", lambda r: (400, {}, {"msg": "bad key " + r.headers.get("x-api-key", "")}))
    mock_api.route("GET", "/echo2", lambda r: (200, {}, {"you_sent": r.headers.get("x-api-key", "")}))
    ns = load(mock_api.url, API_KEY=KEY)
    err = str(ns["_request"]("GET", "/echo"))
    assert KEY not in err and "***" in err
    assert ns["_request"]("GET", "/echo2") == {"you_sent": "***"}


def test_query_and_bearer_auth(load, mock_api):
    mock_api.route("GET", "/pets", lambda r: (200, {}, {}))
    ns = load(mock_api.url, API_KEY=KEY)
    ns["AUTH_KIND"], ns["AUTH_NAME"] = "query", "key"
    ns["_request"]("GET", "/pets")
    assert mock_api.hits("GET", "/pets")[-1].query["key"] == KEY
    ns["AUTH_KIND"], ns["CACHE_TTL_S"] = "bearer", 0
    ns["_request"]("GET", "/pets")
    assert mock_api.hits("GET", "/pets")[-1].headers["authorization"] == f"Bearer {KEY}"


def test_connection_errors_are_reported_without_the_key(load):
    ns = load("http://127.0.0.1:9", API_KEY=KEY, MAX_RETRIES="1")  # nothing listens on port 9
    out = ns["_request"]("GET", "/pets")
    assert out["error"].startswith("request failed") and KEY not in out["error"]


def test_generated_code_has_no_secrets_eval_or_exec():
    api = load_spec(PETSTORE)
    code = render_server(HeuristicDesigner().design(api, 12, []), api)
    calls = {
        n.func.id for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    assert not calls & {"eval", "exec", "compile", "__import__"}
    assert "os.environ.get('PETSTORE_API_KEY')" in code and "follow_redirects=True" not in code
