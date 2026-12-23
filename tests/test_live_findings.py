"""Bugs that live runs against real APIs brought up."""

import importlib.util

from toolforge.codegen import write_server
from toolforge.models import ToolDesign, ToolPlan
from toolforge.spec_loader import parse_spec

INT = {"schema": {"type": "integer"}, "required": True}


def make(tmp_path, monkeypatch, method, op, path="/x/{id}"):
    doc = {"openapi": "3.0.0", "info": {"title": "t"}, "servers": [{"url": "https://api.example.com"}],
           "paths": {path: {method: {"operationId": "op", **op}}}}
    api = parse_spec(doc)
    params = [p.name for p in api.endpoints[0].params]
    plan = ToolPlan(server_name="t", summary="s", tools=[ToolDesign(name="go", op_key="op", description="d", params=params)])
    write_server(plan, api, tmp_path)
    spec = importlib.util.spec_from_file_location("srv", tmp_path / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sent = {}
    monkeypatch.setattr(mod, "_request", lambda method, path, **kw: sent.update(path=path, **kw))
    return mod.go, sent


def test_a_path_and_a_body_parameter_can_share_a_name(tmp_path, monkeypatch):
    body = {"content": {"application/json": {"schema": {"type": "object", "properties": {"id": {"type": "integer"}}}}}}
    go, sent = make(tmp_path, monkeypatch, "put", {"parameters": [{"name": "id", "in": "path", **INT}], "requestBody": body})
    go(7, 8)
    assert sent == {"path": "/x/7", "json": {"id": 8}}


def test_a_query_object_is_sent_as_one_parameter_per_property(tmp_path, monkeypatch):
    query = {"name": "filter", "in": "query", "schema": {"type": "object", "properties": {"q": {"type": "string"}}}}
    limit = {"name": "limit", "in": "query", "schema": {"type": "integer"}}
    go, sent = make(tmp_path, monkeypatch, "get", {"parameters": [query, limit]}, path="/x")
    go(filter={"q": "puma"}, limit=5)
    assert sent["params"] == {"q": "puma", "limit": 5}
    go(limit=5)
    assert sent["params"] == {"limit": 5}


def test_other_object_styles_are_not_spread():
    def exploded(**extra):
        p = {"name": "f", "in": "query", "schema": {"type": "object"}, **extra}
        return parse_spec({"openapi": "3.0.0", "paths": {"/x": {"get": {"parameters": [p]}}}}).endpoints[0].params[0].exploded

    assert exploded() and not exploded(style="deepObject") and not exploded(explode=False)


def test_missing_servers_means_the_host_of_the_spec():
    doc = {"openapi": "3.0.0", "paths": {"/v3/all": {"get": {}}}}
    assert parse_spec(doc, "https://api.example.com/docs/openapi.json").base_url == "https://api.example.com"
    assert parse_spec({**doc, "servers": []}, "https://api.example.com/a.json").base_url == "https://api.example.com"
    assert parse_spec(doc, "local.json").base_url == ""
