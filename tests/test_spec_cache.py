"""Every cached real-world spec parses, completely, into a server that compiles."""

import json
from pathlib import Path

import pytest

from toolforge.codegen import render_server
from toolforge.designer import HeuristicDesigner, check_plan
from toolforge.spec_loader import HTTP_METHODS, load_document, load_spec, parse_spec

CACHE = Path(__file__).parents[1] / "benchmarks" / "spec_cache"
SPECS = sorted(CACHE.glob("*.spec"))


def test_cache_is_present():
    assert len(SPECS) == 18


@pytest.mark.parametrize("path", SPECS, ids=lambda p: p.stem)
def test_real_spec_parses_completely(path):
    api = load_spec(str(path))
    paths = load_document(str(path))["paths"].values()
    assert len(api.endpoints) == sum(isinstance(item.get(m), dict) for item in paths for m in HTTP_METHODS)
    plan = HeuristicDesigner().design(api, 8, [])
    assert check_plan(plan, api, 8) == []
    compile(render_server(plan, api), "server.py", "exec")


def test_params_behind_refs_are_resolved():
    """Parameters, bodies, properties and path items can each be a $ref, or a chain of them."""
    doc = json.loads("""{
      "openapi": "3.0.0",
      "paths": {"/a": {"$ref": "#/x/item"}},
      "x": {"item": {"post": {"parameters": [{"$ref": "#/x/param"}], "requestBody": {"$ref": "#/x/body"}}},
            "param": {"name": "limit", "in": "query", "schema": {"$ref": "#/x/int"}},
            "int": {"$ref": "#/x/int2"}, "int2": {"type": "integer"},
            "body": {"content": {"application/json": {"schema": {"$ref": "#/x/schema"}}}},
            "schema": {"type": "object", "required": ["owner"], "properties": {"owner": {"$ref": "#/x/owner"}}},
            "owner": {"description": "Who", "properties": {"id": {"$ref": "#/x/int"}}}}}""")
    params = parse_spec(doc).endpoints[0].params
    assert [(p.name, p.type, p.required, p.description) for p in params] == [
        ("limit", "integer", False, ""), ("owner", "object", True, "Who")]
