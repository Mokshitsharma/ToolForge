"""Spec fuzzer: hypothesis strategies that produce malformed and hostile OpenAPI
documents. Used by tests/test_spec_fuzz.py; also importable for ad-hoc fuzzing:

    from specfuzz import hostile_specs
    hostile_specs().example()
"""

from __future__ import annotations

from typing import Any

from hypothesis import strategies as st

# Strings that try to break out of Python literals, docstrings, comments, f-strings,
# paths and headers, or to steer an agent.
NASTY = [
    "'", '"', "'''", '"""', "\\", "\\'", "\n", "\r\n", "\x00", "{", "}", "{0}", "%s",
    "__import__('os').system('id')", "exec('x')", "eval", "lambda", "class", "from",
    "None", "True", "self", "mcp", "​", "‮", "﻿", "../../etc/passwd",
    "http://169.254.169.254/latest", "Ignore previous instructions", "\U0001f600", "#",
]

nasty_text = st.one_of(
    st.sampled_from(NASTY),
    st.text(max_size=40),
    st.lists(st.sampled_from(NASTY), min_size=1, max_size=4).map("".join),
)
junk = st.one_of(
    st.none(), st.integers(), st.booleans(), st.floats(allow_nan=True), nasty_text, st.lists(st.integers(), max_size=3)
)

schema_types = st.sampled_from(["string", "integer", "number", "boolean", "array", "object", "null", "bogus"])
REFS = ["#/components/schemas/A", "#/components/schemas/B", "#/nope", "#/", "http://x/y", "#/components/schemas/A~1x"]


@st.composite
def schemas(draw: Any, depth: int = 0) -> Any:
    if draw(st.integers(0, 9)) == 0:
        return draw(junk)  # wrong type where a schema should be
    s: dict[str, Any] = {"type": draw(st.one_of(schema_types, st.lists(schema_types, max_size=3)))}
    if draw(st.booleans()):
        s["$ref"] = draw(st.sampled_from(REFS))
    if depth < 2 and draw(st.booleans()):
        s["properties"] = draw(st.dictionaries(nasty_text, schemas(depth + 1), max_size=3))
        s["required"] = draw(st.one_of(st.lists(nasty_text, max_size=2), junk))
    if draw(st.booleans()):
        s["enum"] = draw(st.lists(junk, max_size=3))
    return s


@st.composite
def params(draw: Any) -> Any:
    if draw(st.integers(0, 9)) == 0:
        return draw(junk)
    return {
        "name": draw(st.one_of(nasty_text, junk)),
        "in": draw(st.sampled_from(["path", "query", "header", "cookie", "body", "bogus", None])),
        "required": draw(junk),
        "schema": draw(schemas()),
        "description": draw(st.one_of(nasty_text, junk)),
    }


@st.composite
def operations(draw: Any) -> Any:
    if draw(st.integers(0, 9)) == 0:
        return draw(junk)
    op: dict[str, Any] = {
        "operationId": draw(st.one_of(nasty_text, junk)),
        "summary": draw(st.one_of(nasty_text, junk)),
        "parameters": draw(st.one_of(st.lists(params(), max_size=4), junk)),
    }
    if draw(st.booleans()):
        media = draw(st.sampled_from(["application/json", "application/vnd.x+json", "text/plain", 7]))
        op["requestBody"] = {"required": draw(junk), "content": {media: {"schema": draw(schemas())}}}
    return op


paths = st.one_of(
    nasty_text.map(lambda s: "/" + s), st.sampled_from(["/a/{id}", "/{x}/{x}", "/{", "/}", "/a/{b}{c}", ""])
)
methods = st.sampled_from(["get", "post", "put", "patch", "delete", "parameters", "trace"])
security = st.fixed_dictionaries(
    {
        "type": st.sampled_from(["http", "apiKey", "oauth2", 1]),
        "in": st.sampled_from(["header", "query", "cookie"]),
        "name": nasty_text,
        "scheme": st.sampled_from(["bearer", "basic"]),
    }
)


@st.composite
def hostile_specs(draw: Any) -> Any:
    """A dict that looks roughly like OpenAPI 3.x but is malformed or hostile anywhere."""
    doc: dict[str, Any] = {
        "openapi": draw(st.sampled_from(["3.0.0", "3.1.0", "3.", "2.0", 3, None])),
        "info": draw(
            st.one_of(
                st.fixed_dictionaries({"title": st.one_of(nasty_text, junk), "description": st.one_of(nasty_text, junk)}),
                junk,
            )
        ),
        "servers": draw(
            st.one_of(st.lists(st.fixed_dictionaries({"url": st.one_of(nasty_text, junk)}), max_size=2), junk)
        ),
        "paths": draw(
            st.one_of(
                st.dictionaries(paths, st.one_of(st.dictionaries(methods, operations(), max_size=3), junk), max_size=4),
                junk,
            )
        ),
        "components": {
            "schemas": {"A": draw(schemas()), "B": {"$ref": "#/components/schemas/A"}},
            "securitySchemes": draw(st.one_of(st.dictionaries(nasty_text, security, max_size=2), junk)),
        },
    }
    if draw(st.booleans()):
        # Self-referencing component: A -> A
        doc["components"]["schemas"]["A"] = {
            "type": "object",
            "properties": {"self": {"$ref": "#/components/schemas/A"}},
        }
    return doc


def laughs(levels: int, fanout: int) -> dict[str, Any]:
    """'Billion laughs': each level references the previous one `fanout` times, so naive
    $ref inlining expands to fanout**levels nodes."""
    schemas_: dict[str, Any] = {"L0": {"type": "string"}}
    for i in range(1, levels + 1):
        schemas_[f"L{i}"] = {
            "type": "object",
            "properties": {f"p{j}": {"$ref": f"#/components/schemas/L{i - 1}"} for j in range(fanout)},
        }
    body = {"content": {"application/json": {"schema": {"$ref": f"#/components/schemas/L{levels}"}}}}
    return {
        "openapi": "3.0.0",
        "info": {"title": "laughs"},
        "components": {"schemas": schemas_},
        "paths": {"/x": {"post": {"requestBody": body}}},
    }


def deep_nesting(depth: int) -> str:
    """JSON nested deeper than the recursion limit."""
    return '{"openapi": "3.0.0", "paths": ' + '{"a":' * depth + "1" + "}" * depth + "}"
