"""Swagger 2.0 specs and form-encoded bodies: read correctly, and sent the way the API expects."""

import json
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

from toolforge.codegen import render_server
from toolforge.designer import HeuristicDesigner, check_plan
from toolforge.spec_loader import load_spec, parse_spec

SHOP = str(Path(__file__).parent / "fixtures" / "swagger2_shop.yaml")
STRIPE_LIKE = {
    "openapi": "3.0.0",
    "info": {"title": "Pay"},
    "servers": [{"url": "https://pay.example.com"}],
    "paths": {
        "/charges": {
            "post": {
                "operationId": "createCharge",
                "requestBody": {
                    "content": {
                        "application/x-www-form-urlencoded": {
                            "schema": {
                                "type": "object",
                                "required": ["amount"],
                                "properties": {
                                    "amount": {"type": "integer"},
                                    "capture": {"type": "boolean"},
                                    "expand": {"type": "array"},
                                    "metadata": {"type": "object"},
                                    "address": {"type": "object"},
                                },
                            },
                            "encoding": {"metadata": {"style": "deepObject"}, "expand": {"style": "deepObject"}},
                        }
                    }
                },
            }
        }
    },
}


def _tools(api, base_url, monkeypatch, prefix):
    monkeypatch.setenv(f"{prefix}_BASE_URL", base_url)
    plan = HeuristicDesigner().design(api, 12, [])
    assert check_plan(plan, api, 12) == []
    ns: dict = {"__name__": "generated_server"}
    exec(compile(render_server(plan, api), "server.py", "exec"), ns)  # noqa: S102 - our own template
    return {t.op_key: ns[t.name] for t in plan.tools}


def test_swagger_2_is_read_like_openapi_3():
    api = load_spec(SHOP)
    assert api.base_url == "https://shop.example.com/v2"
    assert (api.auth.kind, api.auth.name) == ("header", "X-Shop-Key")
    params = {e.op_key: [(p.name, p.location, p.type, p.required) for p in e.params] for e in api.endpoints}
    assert params == {
        "listItems": [("tags", "query", "array", False), ("ids", "query", "array", False)],
        "addItem": [("name", "body", "string", True), ("price", "body", "number", False)],
        "getItem": [("itemId", "path", "integer", True)],
        "login": [("user", "body", "string", True), ("scopes", "body", "array", False)],
    }
    assert api.endpoint("login").body_is_form and not api.endpoint("addItem").body_is_form


@pytest.mark.parametrize(
    ("doc", "source", "expected"),
    [
        ({"basePath": "/api"}, "http://old.example.com/swagger.json", "https://old.example.com/api"),
        ({"host": "h.example.com", "schemes": ["http"]}, "", "http://h.example.com"),
        ({"host": "h.example.com", "schemes": ["wss"]}, "", "https://h.example.com"),
    ],
)
def test_swagger_2_base_url(doc, source, expected):
    api = parse_spec({"swagger": "2.0", "paths": {"/a": {"get": {}}}, **doc}, source)
    assert api.base_url == expected


def test_swagger_2_requests_reach_the_api_in_the_right_shape(mock_api, monkeypatch):
    for method, path in (("GET", "/items"), ("POST", "/items"), ("POST", "/login")):
        mock_api.route(method, path, lambda r: (200, {}, {"ok": True}))
    tools = _tools(load_spec(SHOP), mock_api.url, monkeypatch, "OLD_SHOP")
    tools["listItems"](tags=["a", "b"], ids=[1, 2])
    tools["addItem"](name="Rice", price=90.5)
    tools["login"](user="meera", scopes=["read", "write"])
    assert mock_api.hits("GET", "/items")[0].query == {"tags": "a,b", "ids": "2"}  # ids repeat, the last one is kept
    assert json.loads(mock_api.hits("POST", "/items")[0].body) == {"name": "Rice", "price": 90.5}
    sent = mock_api.hits("POST", "/login")[0]
    assert sent.headers["content-type"] == "application/x-www-form-urlencoded"
    assert parse_qsl(sent.body.decode()) == [("user", "meera"), ("scopes", "read"), ("scopes", "write")]


def test_openapi_3_form_body(mock_api, monkeypatch):
    mock_api.route("POST", "/charges", lambda r: (200, {}, {"id": "ch_1"}))
    api = parse_spec(STRIPE_LIKE)
    assert [p.name for p in api.endpoints[0].params if p.bracketed] == ["expand", "metadata"]
    _tools(api, mock_api.url, monkeypatch, "PAY")["createCharge"](
        amount=500, capture=False, expand=["customer"], metadata={"order": {"id": 7}}, address={"city": "Indore"}
    )
    assert dict(parse_qsl(mock_api.hits("POST", "/charges")[0].body.decode())) == {
        "amount": "500",
        "capture": "false",
        "expand[0]": "customer",
        "metadata[order][id]": "7",
        "address": '{"city": "Indore"}',
    }


def test_file_uploads_are_left_out():
    op = {"parameters": [{"name": "photo", "in": "formData", "type": "file"}], "consumes": ["multipart/form-data"]}
    api = parse_spec({"swagger": "2.0", "host": "h.example.com", "paths": {"/p": {"post": op}}})
    assert api.endpoints[0].params == [] and not api.endpoints[0].body_is_form
