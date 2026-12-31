"""Load an OpenAPI 3.x or Swagger 2.0 document and flatten it into an ApiSpec.

This stage is deliberately deterministic: the endpoint list is ground truth that the
designer agent may choose from, but never invent.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, get_args
from urllib.parse import urljoin, urlsplit

import yaml

from .models import ApiSpec, AuthScheme, Endpoint, Param, ParamType
from .netsafe import MAX_SPEC_BYTES, fetch_text

HTTP_METHODS = ("get", "post", "put", "patch", "delete")
_PARAM_TYPES: tuple[ParamType, ...] = get_args(ParamType)
# $ref inlining copies subtrees, so a small spec of refs-to-refs can expand
# exponentially ("billion laughs"). parse_spec therefore resolves only the parts it reads,
# to the depth it reads them, and this limit covers all of them together.
MAX_EXPANDED_NODES = 2_000_000
MAX_REF_DEPTH = 64
# How many levels of objects and lists below each part are ever looked at.
FORM_TYPE = "application/x-www-form-urlencoded"
INFO_DEPTH = 1
SERVERS_DEPTH = 4  # [server] -> variables -> variable -> default
AUTH_DEPTH = 2  # scheme name -> scheme -> type/in/name
PARAMS_DEPTH = 3  # [param] -> schema -> type/properties
V2_PARAMS_DEPTH = 5  # [param] -> schema -> properties -> property -> type/properties
BODY_DEPTH = 6  # content -> media type -> schema -> properties -> property -> type/properties


class SpecError(ValueError):
    """The document is not a usable OpenAPI 3.x or Swagger 2.0 spec."""


def load_document(source: str) -> dict[str, Any]:
    """Read a spec from a local path or an http(s) URL; JSON and YAML both work."""
    if source.startswith(("http://", "https://")):
        # Public hosts only, bounded redirects, size and time (see netsafe).
        text = fetch_text(source)
    else:
        path = Path(source)
        if path.stat().st_size > MAX_SPEC_BYTES:
            raise SpecError(f"spec file is over the {MAX_SPEC_BYTES}-byte limit")
        text = path.read_text(encoding="utf-8")
    return parse_text(text)


def parse_text(text: str) -> dict[str, Any]:
    """JSON or YAML text -> dict. Malformed input raises SpecError, nothing else."""
    try:
        doc = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        try:
            doc = yaml.safe_load(text)
        except (yaml.YAMLError, RecursionError) as exc:
            raise SpecError(f"spec is neither valid JSON nor YAML: {str(exc)[:200]}") from None
    if not isinstance(doc, dict):
        raise SpecError("spec must be a JSON/YAML object")
    return doc


class _Budget:
    def __init__(self, limit: int) -> None:
        self.left = limit

    def take(self) -> None:
        self.left -= 1
        if self.left < 0:
            raise SpecError("spec expands to too many nodes when $refs are inlined")


def _resolve(
    node: Any,
    root: dict[str, Any],
    seen: frozenset[str] = frozenset(),
    budget: _Budget | None = None,
    depth: int | None = None,
) -> Any:
    """Inline local `#/...` $refs. Cycles are cut off and replaced with a plain object.
    Expansion is bounded (node budget and ref depth) so hostile specs fail fast.
    With `depth`, everything more than that many levels down is returned as it is,
    $refs included; following a $ref does not use up a level."""
    budget = budget or _Budget(MAX_EXPANDED_NODES)
    budget.take()
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/"):
            if ref in seen or len(seen) >= MAX_REF_DEPTH:
                return {"type": "object"}
            target: Any = root
            for part in ref[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                target = target.get(part, {}) if isinstance(target, dict) else {}
            return _resolve(target, root, seen | {ref}, budget, depth)
    if depth is not None:
        if depth <= 0:
            return node
        depth -= 1
    if isinstance(node, dict):
        return {k: _resolve(v, root, seen, budget, depth) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve(v, root, seen, budget, depth) for v in node]
    return node


def _d(value: Any) -> dict[str, Any]:
    """Specs are untrusted: anything that should be an object but isn't becomes {}."""
    return value if isinstance(value, dict) else {}


def _l(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _s(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _schema_type(schema: Any) -> ParamType:
    schema = _d(schema)
    t = schema.get("type")
    if isinstance(t, list):  # OpenAPI 3.1 allows ["string", "null"]
        t = next((x for x in t if x != "null"), "string")
    fallback: ParamType = "object" if schema.get("properties") else "string"
    return next((known for known in _PARAM_TYPES if known == t), fallback)


def _derive_op_key(method: str, path: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", path).strip("_") or "root"
    return f"{method}_{slug}".lower()


def _parse_auth(components: dict[str, Any]) -> AuthScheme:
    schemes = _d(components.get("securitySchemes"))
    for scheme in map(_d, schemes.values()):
        kind = scheme.get("type")
        if kind == "http" and str(scheme.get("scheme", "")).lower() == "bearer":
            return AuthScheme(kind="bearer", name="Authorization")
        if kind == "apiKey" and scheme.get("in") in ("header", "query"):
            return AuthScheme(kind=scheme["in"], name=_s(scheme.get("name")) or "api_key")
    return AuthScheme()


def _parse_params(raw_params: list[dict[str, Any]]) -> list[Param]:
    params = []
    for p in raw_params:
        p = _d(p)
        loc = p.get("in")
        if loc not in ("path", "query", "header") or not _s(p.get("name")):
            continue  # cookie params are out of scope
        params.append(
            Param(
                name=_s(p["name"]),
                location=loc,
                type=_schema_type(p.get("schema")),
                required=bool(p.get("required")) or loc == "path",
                description=_s(p.get("description")),
                exploded=loc == "query" and _schema_type(p.get("schema")) == "object"
                and p.get("style", "form") == "form" and p.get("explode", True) is not False,
                joined=loc == "query" and _schema_type(p.get("schema")) == "array"
                and p.get("style", "form") == "form" and p.get("explode") is False,
            )
        )
    return params


def _parse_form(media: dict[str, Any]) -> list[Param]:
    schema = _d(media.get("schema"))
    required = {r for r in _l(schema.get("required")) if isinstance(r, str)}
    encoding = _d(media.get("encoding"))
    return [
        Param(
            name=name,
            location="body",
            type=_schema_type(prop),
            required=name in required,
            description=_s(_d(prop).get("description")),
            bracketed=_d(encoding.get(name)).get("style") == "deepObject",
        )
        for name, prop in _d(schema.get("properties")).items()
        if isinstance(name, str) and name.strip()
    ]


def _parse_body(body: dict[str, Any]) -> tuple[list[Param], bool]:
    """Parameters of a JSON body, and whether the whole body is one parameter."""
    content = _d(body.get("content"))
    media = _d(content.get("application/json")) or next(
        (_d(v) for k, v in content.items() if isinstance(k, str) and k.endswith("+json") and _d(v)), {}
    )
    if not media:
        return [], False
    schema = _d(media.get("schema"))
    props = schema.get("properties")
    if schema.get("type", "object") == "object" and isinstance(props, dict) and props:
        required = {r for r in _l(schema.get("required")) if isinstance(r, str)}
        return [
            Param(
                name=name,
                location="body",
                type=_schema_type(prop),
                required=name in required,
                description=_s(_d(prop).get("description")),
            )
            for name, prop in props.items()
            if isinstance(name, str) and name.strip()
        ], False
    # Arrays, primitives or free-form objects: expose the whole body as one param.
    return [
        Param(
            name="body",
            location="body",
            type=_schema_type(schema),
            required=bool(body.get("required")),
            description=_s(body.get("description")) or "JSON request body",
        )
    ], True


def _v2_operation(params: list[dict[str, Any]], consumes: list[Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Swagger 2.0 keeps the body among the parameters, and a parameter's type on the parameter itself.
    Returns the same operation the OpenAPI 3 way: (parameters, requestBody)."""
    plain, body = [], {}
    fields: dict[str, Any] = {}
    for p in params:
        if p.get("in") == "body":
            kinds = [c for c in consumes if isinstance(c, str)] or ["application/json"]
            body = {
                "content": {kind: {"schema": p.get("schema")} for kind in kinds},
                "required": p.get("required"),
                "description": p.get("description"),
            }
        elif p.get("in") == "formData" and p.get("type") != "file" and _s(p.get("name")):
            fields[_s(p["name"])] = p
        else:
            plain.append({**p, "schema": p, "explode": p.get("collectionFormat") == "multi"})
    if fields and (FORM_TYPE in consumes or not consumes):
        required = [name for name, p in fields.items() if p.get("required") is True]
        body = {"content": {FORM_TYPE: {"schema": {"properties": fields, "required": required}}}}
    return plain, body


def _v2_servers(doc: dict[str, Any], source: str) -> list[Any]:
    base = _s(doc.get("basePath")) or "/"
    host = _s(doc.get("host")) or (urlsplit(source).netloc if source.startswith(("http://", "https://")) else "")
    if not host:
        return [{"url": base}]
    schemes = [s for s in _l(doc.get("schemes")) if s in ("http", "https")]
    scheme = "https" if "https" in schemes or not schemes else "http"
    return [{"url": f"{scheme}://{host}/{base.lstrip('/')}"}]


def _base_url(servers: list[Any], source: str) -> str:
    """First server URL, with {variables} filled from their defaults and relative URLs
    (common in real specs, e.g. "/api/v3") resolved against where the spec came from."""
    # No `servers` means one server with the URL "/" (OpenAPI 3, section 4.7.1).
    server = _d(servers[0]) if servers else {}
    url = _s(server.get("url"))
    for name, var in _d(server.get("variables")).items():
        url = url.replace("{" + str(name) + "}", str(_d(var).get("default", "")))
    if source.startswith(("http://", "https://")) and not url.startswith(("http://", "https://")):
        url = urljoin(source, url or "/")
    return url.rstrip("/")


def has_address(base_url: str) -> bool:
    """False if the spec gives no server, or only a path such as /api/v2."""
    parts = urlsplit(base_url)
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def with_address(base_url: str, given: str) -> str:
    """The address a person gave for the API. If it is only a host, the path from the spec is kept."""
    given = given.strip().rstrip("/")
    parts = urlsplit(given)
    if not has_address(given) or parts.username or parts.query or parts.fragment or any(c.isspace() for c in given):
        raise SpecError(f"not an API address: {given[:200]!r}. Give a full one, such as https://api.example.com/v1")
    path = urlsplit(base_url).path.rstrip("/")
    return f"{given}/{path.lstrip('/')}" if path and not parts.path else given


def parse_spec(doc: dict[str, Any], source: str = "") -> ApiSpec:
    if not isinstance(doc, dict):
        raise SpecError("spec must be a JSON/YAML object")
    try:
        return _parse_spec(doc, source)
    except RecursionError:
        raise SpecError("spec is nested too deeply") from None


def _parse_spec(doc: dict[str, Any], source: str) -> ApiSpec:
    version = str(doc.get("openapi", ""))
    v2 = str(doc.get("swagger", "")) in ("2.0", "2")  # unquoted YAML reads 2.0 as a number
    if not version.startswith("3.") and not v2:
        raise SpecError(
            f"only OpenAPI 3.x and Swagger 2.0 are supported (got {version or doc.get('swagger') or 'unknown'})"
        )
    params_depth = V2_PARAMS_DEPTH if v2 else PARAMS_DEPTH
    budget = _Budget(MAX_EXPANDED_NODES)

    def resolve(node: Any, depth: int) -> Any:
        return _resolve(node, doc, budget=budget, depth=depth)

    info = _d(resolve(doc.get("info"), INFO_DEPTH))
    servers = _v2_servers(doc, source) if v2 else _l(resolve(doc.get("servers"), SERVERS_DEPTH))
    components = {} if v2 else _d(resolve(doc.get("components"), 1))
    schemes = doc.get("securityDefinitions") if v2 else components.get("securitySchemes")
    components["securitySchemes"] = resolve(schemes, AUTH_DEPTH)
    endpoints: list[Endpoint] = []
    used_keys: set[str] = set()

    for path, item in _d(resolve(doc.get("paths"), 1)).items():
        item = resolve(item, 1)
        if not isinstance(item, dict) or not isinstance(path, str):
            continue
        shared = [p for p in _l(resolve(item.get("parameters"), params_depth)) if isinstance(p, dict)]
        for method in HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            # Operation-level params override path-level ones with the same name + location.
            merged = {(str(p.get("name")), str(p.get("in"))): p for p in shared}
            merged.update(
                {
                    (str(p.get("name")), str(p.get("in"))): p
                    for p in _l(resolve(op.get("parameters"), params_depth))
                    if isinstance(p, dict)
                }
            )
            op_params = list(merged.values())
            if v2:
                consumes = _l(op.get("consumes")) or _l(doc.get("consumes"))
                op_params, body = _v2_operation(op_params, consumes)
            else:
                body = _d(resolve(op.get("requestBody"), BODY_DEPTH))
            body_params, raw = _parse_body(body)
            form = [] if body_params else _parse_form(_d(_d(body.get("content")).get(FORM_TYPE)))

            key = _s(op.get("operationId")) or _derive_op_key(method, path)
            base, n = key, 2
            while key in used_keys:
                key, n = f"{base}_{n}", n + 1
            used_keys.add(key)

            endpoints.append(
                Endpoint(
                    op_key=key,
                    method=method.upper(),
                    path=path,
                    summary=_s(op.get("summary")),
                    description=_s(op.get("description")),
                    params=_parse_params(op_params) + body_params + form,
                    body_is_raw=raw,
                    body_is_form=bool(form),
                )
            )

    if not endpoints:
        raise SpecError("spec has no operations under `paths`")
    return ApiSpec(
        title=_s(info.get("title")) or "api",
        description=_s(info.get("description")),
        base_url=_base_url(servers, source),
        auth=_parse_auth(components),
        endpoints=endpoints,
    )


def load_spec(source: str) -> ApiSpec:
    return parse_spec(load_document(source), source)
