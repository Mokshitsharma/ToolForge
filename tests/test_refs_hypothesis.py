"""Property tests for $ref inlining (spec_loader._resolve), including cycles."""

import json

from hypothesis import given, settings
from hypothesis import strategies as st

from toolforge import spec_loader
from toolforge.spec_loader import SpecError, _resolve

PROPS = settings(max_examples=300, derandomize=True, deadline=None)
NAMES = [f"S{i}" for i in range(6)]


@st.composite
def ref_graphs(draw, allow_cycles=True):
    """components/schemas where each schema has properties pointing at others.
    Without cycles, edges only go from Si to Sj with j < i (a DAG)."""
    schemas = {}
    for i, name in enumerate(NAMES):
        targets = NAMES if allow_cycles else NAMES[:i]
        refs = draw(st.lists(st.sampled_from(targets), max_size=3)) if targets else []
        props = {f"p{k}": {"$ref": f"#/components/schemas/{t}"} for k, t in enumerate(refs)}
        props["leaf"] = {"type": draw(st.sampled_from(["string", "integer"]))}
        schemas[name] = {"type": "object", "properties": props}
    return {"components": {"schemas": schemas}}


def _local_refs(node):
    if isinstance(node, dict):
        ref = node.get("$ref")
        here = [ref] if isinstance(ref, str) and ref.startswith("#/") else []
        return here + [r for v in node.values() for r in _local_refs(v)]
    if isinstance(node, list):
        return [r for v in node for r in _local_refs(v)]
    return []


def _expand(name, schemas):
    """Reference expansion for DAGs, written independently of _resolve."""
    out = {"type": "object", "properties": {}}
    for k, v in schemas[name]["properties"].items():
        out["properties"][k] = _expand(v["$ref"].rsplit("/", 1)[1], schemas) if "$ref" in v else dict(v)
    return out


@PROPS
@given(ref_graphs(allow_cycles=True))
def test_cycles_terminate_and_leave_no_local_refs(doc):
    resolved = _resolve(doc, doc)
    assert _local_refs(resolved) == []
    json.dumps(resolved)  # finite and serializable


@PROPS
@given(ref_graphs(allow_cycles=False))
def test_acyclic_refs_expand_exactly(doc):
    resolved = _resolve(doc, doc)
    schemas = doc["components"]["schemas"]
    for name in NAMES:
        assert resolved["components"]["schemas"][name] == _expand(name, schemas)


@PROPS
@given(ref_graphs(allow_cycles=True))
def test_resolve_is_idempotent(doc):
    once = _resolve(doc, doc)
    assert _resolve(once, once) == once


@PROPS
@given(ref_graphs(allow_cycles=True), st.integers(1, 50))
def test_budget_only_ever_raises_spec_error(doc, budget):
    try:
        _resolve(doc, doc, budget=spec_loader._Budget(budget))
    except SpecError as exc:
        assert "too many nodes" in str(exc)


def test_self_cycle_is_replaced_by_plain_object():
    doc = {"components": {"schemas": {"A": {"properties": {"me": {"$ref": "#/components/schemas/A"}}}}}}
    out = _resolve(doc, doc)
    assert out["components"]["schemas"]["A"]["properties"]["me"]["properties"]["me"] == {"type": "object"}


def test_escaped_pointer_segments_and_missing_targets():
    doc = {"a/b": {"t~x": 1}, "x": {"$ref": "#/a~1b"}, "y": {"$ref": "#/missing/deep"}, "z": {"$ref": "http://remote/x"}}
    out = _resolve(doc, doc)
    assert out["x"] == {"t~x": 1}
    assert out["y"] == {}
    assert out["z"] == {"$ref": "http://remote/x"}  # remote refs are never fetched
