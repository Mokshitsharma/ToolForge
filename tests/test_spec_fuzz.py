"""Fuzzing the spec loader and code generator with malformed and hostile documents
(tests/specfuzz.py). Properties:
  * parse_spec either returns an ApiSpec or raises SpecError - never anything else;
  * whatever parses, the generated server compiles, passes the code audit and keeps
    every spec string inside a literal (no new names, calls or imports appear).
Seeds are fixed (derandomize=True) so CI runs are reproducible.
"""

import ast
import json
from functools import cache
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from specfuzz import deep_nesting, hostile_specs, laughs

from toolforge.auditor import audit_source
from toolforge.codegen import render_server
from toolforge.designer import HeuristicDesigner, check_plan
from toolforge.models import ApiSpec
from toolforge.spec_loader import SpecError, load_spec, parse_spec, parse_text

FUZZ = settings(max_examples=200, derandomize=True, deadline=None, suppress_health_check=list(HealthCheck))
PETSTORE = str(Path(__file__).parent / "fixtures" / "petstore.yaml")
ALLOWED_IMPORTS = {
    "annotations", "_json", "json", "os", "secrets", "threading", "time", "Any", "parse_qsl",
    "quote", "urljoin", "urlsplit", "httpx", "MCPServer", "ToolAnnotations",
}


def _calls(src: str) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call):
            f = node.func
            out.add(f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else "?")
    return out


@cache
def _template_calls() -> frozenset[str]:
    """Names called by a server generated from a benign spec: the allowed vocabulary."""
    api = load_spec(PETSTORE)
    return frozenset(_calls(render_server(HeuristicDesigner().design(api, 50, []), api)))


@FUZZ
@given(hostile_specs())
def test_parser_only_raises_spec_error(doc):
    try:
        api = parse_spec(doc, "https://example.com/spec.json")
    except SpecError:
        return
    assert isinstance(api, ApiSpec) and api.endpoints


@FUZZ
@given(hostile_specs())
def test_generated_code_from_hostile_specs_is_inert(doc):
    try:
        api = parse_spec(doc)
    except SpecError:
        return
    plan = HeuristicDesigner().design(api, 50, [])
    if check_plan(plan, api, 50):
        return  # the graph would send this back to the designer; nothing is generated
    src = render_server(plan, api)
    compile(src, "server.py", "exec")
    assert audit_source(src) == []
    tree = ast.parse(src)
    imports = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import | ast.ImportFrom) for a in n.names}
    assert imports <= ALLOWED_IMPORTS
    assert _calls(src) <= _template_calls() | {t.name for t in plan.tools}


@pytest.mark.parametrize("text", ["", "   ", "[]", "42", "null", "{", "key: [unclosed", "\x00\x01", "- a\n- b"])
def test_malformed_text_raises_spec_error(text):
    with pytest.raises(SpecError):
        parse_spec(parse_text(text))


def test_billion_laughs_is_cut_off():
    with pytest.raises(SpecError, match="too many nodes"):
        parse_spec(laughs(levels=30, fanout=3))


def test_moderate_fanout_still_parses():
    api = parse_spec(laughs(levels=4, fanout=3))
    assert api.endpoints[0].params[0].name == "p0"


def test_deeply_nested_json_is_a_spec_error():
    with pytest.raises(SpecError):
        parse_spec(parse_text(deep_nesting(100_000)))


def test_fuzz_documents_are_plain_json():
    """Fuzzer output is plain JSON-able data, so a failing case can be saved and replayed."""
    assert parse_spec(json.loads(json.dumps(laughs(2, 2)))).title == "laughs"
