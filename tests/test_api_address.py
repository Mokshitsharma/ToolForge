"""A spec without an API address: the build asks for one."""

import time

import pytest
from starlette.testclient import TestClient
from typer.testing import CliRunner

from toolforge import cli, web
from toolforge.spec_loader import SpecError, has_address, with_address

SPEC = """
openapi: 3.0.0
info: {title: Shop, version: "1"}
SERVERS
paths:
  /items:
    get:
      operationId: listItems
      summary: List items
      responses: {"200": {description: ok}}
"""
NO_SERVER = SPEC.replace("SERVERS\n", "")
ONLY_PATH = SPEC.replace("SERVERS", "servers: [{url: /api/v2}]")
WITH_SERVER = SPEC.replace("SERVERS", "servers: [{url: 'https://shop.example.com/v1'}]")
runner = CliRunner()


def build(tmp_path, spec, *args, answers=None):
    (tmp_path / "spec.yaml").write_text(spec, encoding="utf-8")
    out = tmp_path / "out"
    cmd = ["build", str(tmp_path / "spec.yaml"), "--out", str(out), "--designer", "heuristic", "--tester", "none", *args]
    result = runner.invoke(cli.app, cmd, input=answers)
    assert result.exit_code == 0, result.output
    return result.output, (out / "server.py").read_text(encoding="utf-8")


def test_with_address():
    assert not has_address("") and not has_address("/api/v2") and has_address("http://localhost:8000")
    assert with_address("", " https://a.example.com/ ") == "https://a.example.com"
    assert with_address("/api/v2", "https://a.example.com") == "https://a.example.com/api/v2"  # the spec's path is kept
    assert with_address("/api/v2", "https://a.example.com/v9") == "https://a.example.com/v9"
    for bad in ("a.example.com", "ftp://a.example.com", "https://", "https://u:p@a.example.com", "https://a.example.com/x y"):
        with pytest.raises(SpecError):
            with_address("", bad)


def test_build_asks_until_the_address_is_usable(tmp_path):
    output, server = build(tmp_path, ONLY_PATH, answers="shop.example.com\nhttps://shop.example.com\na\n")
    assert "only the path /api/v2" in output and "not an API address" in output
    assert "'https://shop.example.com/api/v2'" in server


def test_build_without_an_answer_says_what_to_set(tmp_path):
    output, server = build(tmp_path, NO_SERVER, answers="\na\n")
    assert "'unset'" in server and "shop_BASE_URL".upper() in output.replace("\n", "")


def test_build_does_not_ask_when_unattended_or_when_the_spec_has_one(tmp_path):
    output, server = build(tmp_path, NO_SERVER, "--yes")
    assert "gives no API address (" not in output and "--base-url" in output and "'unset'" in server
    output, server = build(tmp_path, WITH_SERVER, answers="a\n")
    assert "no API address" not in output.lower() and "'https://shop.example.com/v1'" in server


def test_base_url_option(tmp_path):
    output, server = build(tmp_path, NO_SERVER, "--yes", "--base-url", "https://test.example.com/v1/")
    assert "'https://test.example.com/v1'" in server and "no api address" not in output.lower()


def test_web_asks_for_the_address(monkeypatch, tmp_path):
    monkeypatch.setattr(web, "QUOTAS", web.Quotas(100, 100))
    monkeypatch.setattr(web, "JOBS", web.JobManager(1, 4))
    monkeypatch.setattr(web, "OUTPUT_ROOT", tmp_path)

    def wait_for(client, run_id, kind):
        for _ in range(200):
            last = client.get(f"/api/runs/{run_id}").json()["last"] or {}
            if last.get("type") == kind:
                return last
            time.sleep(0.05)
        raise AssertionError(f"no {kind} event; last: {last}")

    with TestClient(web.app) as client:
        body = {"spec_text": NO_SERVER, "designer": "heuristic", "tester": "none"}
        assert client.post("/api/runs", json={**body, "base_url": "nonsense"}).status_code == 400
        run_id = client.post("/api/runs", json=body).json()["run_id"]
        assert wait_for(client, run_id, "address")["api_title"] == "Shop"
        url = f"/api/runs/{run_id}/review"
        assert client.post(url, json={"action": "approve"}).status_code == 409
        assert client.post(url, json={"action": "address", "base_url": "https://shop.example.com"}).status_code == 200
        wait_for(client, run_id, "review")
        assert client.post(url, json={"action": "address"}).status_code == 400
        assert client.post(url, json={"action": "approve"}).status_code == 200
        wait_for(client, run_id, "done")
        assert "'https://shop.example.com'" in client.get(f"/api/runs/{run_id}/files/server.py").text


def test_web_run_ends_when_nobody_answers():
    run = web.Run()
    run.decisions.put({"action": "reject"})
    assert run.ask_address({}) == "" and run.review({}) == {"action": "reject"}
