"""Load an OpenAPI 3.x document and flatten it into an ApiSpec.

This stage is deliberately deterministic: the endpoint list is ground truth that the
designer agent may choose from, but never invent.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx
import yaml

from .models import ApiSpec, AuthScheme, Endpoint, Param

HTTP_METHODS = ("get", "post", "put", "patch", "delete")
_TYPE_MAP = {"string", "integer", "number", "boolean", "array", "object"}


class SpecError(ValueError):
    """The document is not a usable OpenAPI 3.x spec."""


def load_document(source: str) -> dict[str, Any]:
    """Read a spec from a local path or an http(s) URL; JSON and YAML both work."""
    if source.startswith(("http://", "https://")):
        resp = httpx.get(source, timeout=30.0, follow_redirects=True)
        resp.raise_for_status()
        text = resp.text
    else:
        text = Path(source).read_text(encoding="utf-8")
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        doc = yaml.safe_load(text)
    if not isinstance(doc, dict):
        raise SpecError("spec must be a JSON/YAML object")
    return doc


def _resolve(node: Any, root: dict[str, Any], seen: frozenset[str] = frozenset()) -> Any:
    """Inline local `#/...` $refs. Cycles are cut off and replaced with a plain object."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/"):
            if ref in seen:
                return {"type": "object"}
            target: Any = root
            for part in ref[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                target = target.get(part, {}) if isinstance(target, dict) else {}
            return _resolve(target, root, seen | {ref})
        return {k: _resolve(v, root, seen) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve(v, root, seen) for v in node]
    return node


def _schema_type(schema: dict[str, Any] | None) -> str:
    t = (schema or {}).get("type")
    if isinstance(t, list):  # OpenAPI 3.1 allows ["string", "null"]
        t = next((x for x in t if x != "null"), "string")
    if t in _TYPE_MAP:
        return t
    if (schema or {}).get("properties"):
        return "object"
    return "string"


def _derive_op_key(method: str, path: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", path).strip("_") or "root"
    return f"{method}_{slug}".lower()


def _parse_auth(doc: dict[str, Any]) -> AuthScheme:
    schemes = (doc.get("components") or {}).get("securitySchemes") or {}
    for scheme in schemes.values():
        kind = scheme.get("type")
        if kind == "http" and str(scheme.get("scheme", "")).lower() == "bearer":
            return AuthScheme(kind="bearer", name="Authorization")
        if kind == "apiKey" and scheme.get("in") in ("header", "query"):
            return AuthScheme(kind=scheme["in"], name=scheme.get("name", "api_key"))
    return AuthScheme()


def _parse_params(raw_params: list[dict[str, Any]]) -> list[Param]:
    params = []
    for p in raw_params:
        loc = p.get("in")
        if loc not in ("path", "query", "header") or not p.get("name"):
            continue  # cookie params are out of scope
        params.append(
            Param(
                name=p["name"],
                location=loc,
                type=_schema_type(p.get("schema")),
                required=bool(p.get("required")) or loc == "path",
                description=(p.get("description") or "").strip(),
            )
        )
    return params


def _parse_body(op: dict[str, Any]) -> tuple[list[Param], bool]:
    body = op.get("requestBody") or {}
    content = body.get("content") or {}
    media = content.get("application/json") or next(
        (v for k, v in content.items() if k.endswith("+json")), None
    )
    if not media:
        return [], False
    schema = media.get("schema") or {}
    props = schema.get("properties")
    if schema.get("type", "object") == "object" and isinstance(props, dict) and props:
        required = set(schema.get("required") or [])
        return [
            Param(
                name=name,
                location="body",
                type=_schema_type(prop),
                required=name in required,
                description=(prop.get("description") or "").strip(),
            )
            for name, prop in props.items()
        ], False
    # Arrays, primitives or free-form objects: expose the whole body as one param.
    return [
        Param(
            name="body",
            location="body",
            type=_schema_type(schema),
            required=bool(body.get("required")),
            description=(body.get("description") or "JSON request body").strip(),
        )
    ], True


def _base_url(servers: list[Any], source: str) -> str:
    """First server URL, with {variables} filled from their defaults and relative URLs
    (common in real specs, e.g. "/api/v3") resolved against where the spec came from."""
    if not servers or not isinstance(servers[0], dict):
        return ""
    url = str(servers[0].get("url") or "")
    for name, var in (servers[0].get("variables") or {}).items():
        url = url.replace("{" + name + "}", str((var or {}).get("default", "")))
    if source.startswith(("http://", "https://")) and not url.startswith(("http://", "https://")):
        url = urljoin(source, url or "/")
    return url.rstrip("/")


def parse_spec(doc: dict[str, Any], source: str = "") -> ApiSpec:
    version = str(doc.get("openapi", ""))
    if not version.startswith("3."):
        raise SpecError(
            f"only OpenAPI 3.x is supported (got {version or doc.get('swagger') or 'unknown'})"
        )
    doc = _resolve(doc, doc)
    info = doc.get("info") or {}
    servers = doc.get("servers") or []
    endpoints: list[Endpoint] = []
    used_keys: set[str] = set()

    for path, item in (doc.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        shared = item.get("parameters") or []
        for method in HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            # Operation-level params override path-level ones with the same name + location.
            merged = {(p.get("name"), p.get("in")): p for p in shared}
            merged.update({(p.get("name"), p.get("in")): p for p in op.get("parameters") or []})
            body_params, raw = _parse_body(op)

            key = op.get("operationId") or _derive_op_key(method, path)
            base, n = key, 2
            while key in used_keys:
                key, n = f"{base}_{n}", n + 1
            used_keys.add(key)

            endpoints.append(
                Endpoint(
                    op_key=key,
                    method=method.upper(),
                    path=path,
                    summary=(op.get("summary") or "").strip(),
                    description=(op.get("description") or "").strip(),
                    params=_parse_params(list(merged.values())) + body_params,
                    body_is_raw=raw,
                )
            )

    if not endpoints:
        raise SpecError("spec has no operations under `paths`")
    return ApiSpec(
        title=info.get("title") or "api",
        description=(info.get("description") or "").strip(),
        base_url=_base_url(servers, source),
        auth=_parse_auth(doc),
        endpoints=endpoints,
    )


def load_spec(source: str) -> ApiSpec:
    return parse_spec(load_document(source), source)
