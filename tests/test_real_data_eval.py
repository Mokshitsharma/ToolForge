"""The real-data evaluation itself: which calls it may make, how it scores them, and its request guard."""

import asyncio
import os

import pytest
import yaml

from scripts import real_data_eval as rde
from toolforge.codegen import write_server
from toolforge.designer import HeuristicDesigner, check_plan
from toolforge.spec_loader import load_spec, parse_spec

THING = {"type": "object", "properties": {"id": {"type": "integer"}, "name": {"type": "string"}}}


def _op(schema, **extra):
    return {"get": {"responses": {"200": {"description": "ok", "content": {"application/json": {"schema": schema}}}}, **extra}}


@pytest.fixture
def drive(mock_api, tmp_path):
    """Build a server for `paths`, then make the calls the evaluation would make."""
    if os.name == "nt":
        pytest.skip("the evaluation's command line is quoted for POSIX shells")

    def _drive(paths, values=None):
        spec = tmp_path / "openapi.yaml"
        spec.write_text(yaml.safe_dump({"openapi": "3.0.0", "info": {"title": "Shop", "version": "1"},
                                        "servers": [{"url": mock_api.url}], "paths": paths}))
        api = load_spec(str(spec))
        plan = HeuristicDesigner().design(api, 12, [])
        write_server(plan, api, tmp_path / "out")
        calls = []
        for tool in plan.tools:
            ep = api.endpoint(tool.op_key)
            schema = paths[ep.path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
            path = ep.path
            for v in values or []:
                path = path.replace("{" + v["name"] + "}", str(v["value"]))
            calls.append({"tool": tool.name, "values": [v for v in values or [] if "{" + v["name"] + "}" in ep.path],
                          "url": mock_api.url + path, "type": schema.get("type"),
                          "properties": sorted(schema.get("properties", {}))})
        rows = asyncio.run(rde._drive(tmp_path / "out" / "server.py", calls, tmp_path / "log.jsonl"))
        return {r["tool"]: r for r in rows}

    return _drive


def test_good_answers_pass_and_bad_ones_are_explained(drive, mock_api):
    mock_api.route("GET", "/a", lambda r: (200, {}, [{"id": 1}, {"id": 2}]))
    mock_api.route("GET", "/b/7", lambda r: (200, {}, {"id": 7}))
    mock_api.route("GET", "/c", lambda r: (404, {}, {"message": "gone"}))
    mock_api.route("GET", "/d", lambda r: (200, {}, {"unrelated": 1}))
    rows = drive({"/a": _op({"type": "array", "items": THING}), "/c": _op(THING), "/d": _op(THING),
                  "/b/{thingId}": _op(THING, parameters=[{"name": "thingId", "in": "path", "required": True,
                                                         "schema": {"type": "integer"}, "example": 7}])},
                 [{"name": "thingId", "in": "path", "value": 7}])
    causes = [r["cause"] for r in rows.values()]
    assert causes == ["pass", "pass", "api: not found (404/410)", "api: answer does not match the spec"], rows


def test_single_item_and_empty_lists_pass(drive, mock_api):
    mock_api.route("GET", "/a", lambda r: (200, {}, [{"id": 1}]))
    mock_api.route("GET", "/b", lambda r: (200, {}, []))
    rows = drive({"/a": _op({"type": "array"}), "/b": _op({"type": "array"})})
    assert [r["cause"] for r in rows.values()] == ["pass", "pass"], rows


def test_a_web_page_an_unpromised_list_and_a_server_error_do_not_pass(drive, mock_api):
    mock_api.route("GET", "/a", lambda r: (200, {"Content-Type": "text/html"}, b"<!DOCTYPE html><p>for sale</p>"))
    mock_api.route("GET", "/b", lambda r: (200, {}, [{"id": 1}]))
    mock_api.route("GET", "/c", lambda r: (503, {}, {}))  # the server would normally retry this one
    mock_api.route("GET", "/d", lambda r: (302, {"Location": "http://other.example.org/"}, None))
    rows = drive({p: _op(THING) for p in ("/a", "/b", "/c", "/d")})
    bad = "api: answer does not match the spec"
    assert [r["cause"] for r in rows.values()] == [
        bad, bad, "dead: HTTP 5xx", "toolforge: redirect to another host refused"], rows
    assert len(mock_api.hits("GET", "/c")) == 1


def test_the_guard_stops_after_five_requests_a_second_apart(drive, mock_api):
    for i in range(6):
        mock_api.route("GET", f"/{i}", lambda r: (200, {}, {"id": 1}))
    rows = list(drive({f"/{i}": _op(THING) for i in range(6)}).values())
    assert [r["cause"] for r in rows[:5]] == ["pass"] * 5
    assert rows[5]["cause"].startswith("not made")


def test_only_public_keyless_reads_are_chosen():
    keyed = {"components": {"securitySchemes": {"k": {"type": "apiKey"}}}, "security": [{"k": []}]}
    assert rde.why_not({}, "/items", [], {}) == ""
    assert rde.why_not({"security": []}, "/items", [], keyed) == ""
    assert "key" in rde.why_not({}, "/items", [], keyed)
    assert "key" in rde.why_not({"responses": {"401": {}}}, "/items", [], {})
    assert "key" in rde.why_not({}, "/items", [{"name": "api_key", "in": "query", "required": True}], {})
    assert "change" in rde.why_not({}, "/items/delete", [], {})
    assert "no example" in rde.why_not({}, "/items/{id}", [{"name": "id", "in": "path", "required": True}], {})


def test_sample_is_disjoint_and_the_right_size():
    import json
    data = json.loads(rde.SAMPLE.read_text(encoding="utf-8"))
    providers = {s: {r["path"].split("/")[1] for r in data[s]} for s in ("dev", "final")}
    assert len(data["dev"]) == len(providers["dev"]) == 40
    assert len(data["final"]) == len(providers["final"]) == 100
    assert not providers["dev"] & providers["final"]
    assert not (providers["dev"] | providers["final"]) & rde.USED


def test_long_tool_names_that_start_alike_stay_distinct():
    """Found by the final run: this used to loop forever."""
    paths = {f"/{'very_long_segment_' * 4}{end}": _op(THING) for end in ("a", "b", "c")}
    api = parse_spec({"openapi": "3.0.0", "info": {"title": "Shop"}, "paths": paths})
    plan = HeuristicDesigner().design(api, 12, [])
    assert check_plan(plan, api, 12) == []
    assert len({t.name for t in plan.tools}) == 3
