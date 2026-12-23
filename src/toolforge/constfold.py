"""Static constant folding for the auditor.

Disguised flaws hide a value (`"AK" + "IA..."`, `b64decode("...")`) or a function
(`getattr(builtins, "ev" + "al")`, `from os import system as s`) behind harmless-looking
code. This module works out, without running anything, what such expressions evaluate to:
either a plain constant or a `Ref`, the dotted name of a module, builtin or attribute.

The server source is untrusted, so only a fixed list of pure operations is evaluated and
every result is bounded in size and total steps. Anything else is "unknown", never guessed.
"""

from __future__ import annotations

import ast
import base64
import binascii
import builtins
import codecs
import itertools
import json
import re
import zlib
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote, unquote_plus, unquote_to_bytes, urljoin, urlunparse, urlunsplit

MAX_LEN = 20_000  # characters or items in any folded value
MAX_UNROLL = 512  # iterations of one loop
MAX_LOOP_STEPS = 100_000  # folded nodes per file while unrolling loops
MAX_TEXT = 5_000_000  # total characters kept in `strings`
MAX_INT_BITS = 8192
MAX_OPTIONS = 16  # alternatives followed for one value
MAX_CALL_DEPTH = 5  # the file's own functions calling each other
MAX_CALL_STEPS = 30_000  # folded nodes per file while following such calls
_BUILTINS = frozenset(dir(builtins))
_BUILTIN_MODULES = {"builtins", "__builtins__", "__builtin__"}
# Names that hold a credential. An alias or a string built from one is still a credential;
# a slice, a length or a comparison is not.
_SECRET_VARIABLE = re.compile(
    r"(api_?key|token|secret|password|passwd|credential)(?!.*_(url|uri|header|name|count|limit|ttl|file|path|prefix)$)", re.I
)
_SECRET_NAME = re.compile(r"(^|_)(api_?key|access_token|auth_token|client_secret|password|passwd)$", re.I)


class Ref:
    """The object a dotted name stands for, e.g. Ref("os.system")."""

    def __init__(self, name: str) -> None:
        self.name = name

    def attr(self, name: str) -> Ref:
        if self.name in _BUILTIN_MODULES:  # builtins.eval and eval are the same function
            return self if name == "__dict__" else Ref(name)
        return Ref(f"{self.name}.{name}")


class _Namespace:
    """globals() / locals(): names looked up by string."""

    def __init__(self, env: dict[str, Any]) -> None:
        self.env = env

    def lookup(self, key: Any) -> Any:
        return self.env.get(key, Ref(key) if key in _BUILTINS or key in _BUILTIN_MODULES else UNKNOWN)


class _Unknown:
    pass


class _Function:
    """A function defined in the file; calls to it are followed."""

    def __init__(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, env: dict[str, Any]) -> None:
        self.node = node
        self.env = env
        self.first: Any = None  # what `self` or `cls` is bound to
        decorators = {d.id if isinstance(d, ast.Name) else "?" for d in getattr(node, "decorator_list", [])}
        self.kind = next(iter(decorators)) if len(decorators) == 1 else "?" if decorators else ""
        self._generator: bool | None = None

    @property
    def followable(self) -> bool:
        if self._generator is None:
            self._generator = any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in ast.walk(self.node))
        return not self._generator and self.kind in {"", "staticmethod", "classmethod", "property"}

    def bind(self, first: Any) -> _Function:
        bound = _Function(self.node, self.env)
        bound._generator, bound.first = self._generator, first
        return bound


class _Object:
    """A class defined in the file, or an instance of one."""

    def __init__(self, attrs: dict[str, Any], cls: _Object | None = None) -> None:
        self.attrs = attrs
        self.cls = cls
        self.sample: _Object | None = None  # an instance built with unknown arguments


class _Either:
    """One of several constants, depending on something only known at run time."""

    def __init__(self, options: list[Any]) -> None:
        self.options = options


class _Secret:
    """A credential read at run time, or text that contains it."""

    def __init__(self, label: str) -> None:
        self.label = label


class _Getter:
    """operator.attrgetter(...) or methodcaller(...); `path` is None when chosen at run time."""

    def __init__(self, path: str | None) -> None:
        self.path = path


UNKNOWN = _Unknown()
_CONST = (str, bytes, int, float, bool, type(None), list, tuple, dict)
_OPAQUE = (_Namespace, Ref, _Function, _Object, _Either, _Secret, _Getter)


def _known(value: Any) -> bool:
    return not isinstance(value, (_Unknown, *_OPAQUE))


def _secret_in(value: Any, depth: int = 3) -> str:
    """The label of a credential held by `value`, directly or inside a small container."""
    if isinstance(value, _Secret):
        return value.label
    if depth and isinstance(value, (list, tuple, dict)) and len(value) <= 100:
        items = value.values() if isinstance(value, dict) else value
        return next(filter(None, (_secret_in(v, depth - 1) for v in items)), "")
    return ""


def _merge(values: list[Any]) -> Any:
    """What a name holds after code paths that left it with `values`. A function reference
    wins over a constant (it may be the dangerous path), then a credential, then every
    constant it can be."""
    first = values[0]
    if all(v is first for v in values):
        return first
    for kind in (Ref, _Secret):
        if found := next((v for v in values if isinstance(v, kind)), None):
            return found
    options: list[Any] = []
    for value in values:
        for option in value.options if isinstance(value, _Either) else [value]:
            if _plain(option) and not any(type(o) is type(option) and o == option for o in options):
                options.append(option)
    if len(options) == 1 and all(_plain(v) for v in values):
        return options[0]
    return _Either(options) if 0 < len(options) <= MAX_OPTIONS else UNKNOWN


def _each(fn: Callable[..., Any], *args: Any) -> Any:
    """`fn` applied to every combination of the alternatives in `args`."""
    if not any(isinstance(a, _Either) for a in args):
        return fn(*args)
    choices = [a.options if isinstance(a, _Either) else [a] for a in args]
    results = [fn(*combo) for combo in itertools.islice(itertools.product(*choices), MAX_OPTIONS)]
    return _merge([_Either([r]) if _plain(r) else UNKNOWN for r in results])


def _plain(value: Any) -> bool:
    """A constant with no Ref or unknown inside it."""
    if isinstance(value, (list, tuple)):
        return all(_plain(v) for v in value)
    if isinstance(value, dict):
        return all(_plain(k) and _plain(v) for k, v in value.items())
    return _known(value)


def _bounded(value: Any) -> Any:
    if isinstance(value, bytearray):
        value = bytes(value)
    if not isinstance(value, (*_CONST, *_OPAQUE)):
        return UNKNOWN
    if isinstance(value, (str, bytes, list, tuple, dict)) and len(value) > MAX_LEN:
        return UNKNOWN
    if isinstance(value, int) and value.bit_length() > MAX_INT_BITS:
        return UNKNOWN
    return value


_BINOPS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.BitXor: lambda a, b: a ^ b,
    ast.BitAnd: lambda a, b: a & b,
    ast.BitOr: lambda a, b: a | b,
    ast.FloorDiv: lambda a, b: a // b,
}


def _percent(template: Any, args: Any) -> Any:
    if isinstance(template, int):
        return template % args
    # Width and precision could ask for gigabytes of padding; plain fields are enough.
    if not isinstance(template, str) or re.search(r"%[^%sdcxr]", template):
        return UNKNOWN
    return template % (tuple(args) if isinstance(args, tuple) else args)


def _times(a: Any, b: Any) -> Any:
    if isinstance(b, (str, bytes, list, tuple)):
        a, b = b, a
    if isinstance(a, (str, bytes, list, tuple)) and len(a) * max(b, 0) > MAX_LEN:
        return UNKNOWN
    return a * b


def _binop(op: ast.operator, left: Any, right: Any) -> Any:
    if isinstance(op, (ast.Add, ast.Mod)) and (label := _secret_in(left) or _secret_in(right)):
        return _Secret(label)
    if isinstance(left, _Either) or isinstance(right, _Either):
        return _each(lambda a, b: _binop(op, a, b), left, right)
    if not (_plain(left) and _plain(right)):
        return UNKNOWN
    if isinstance(op, ast.Mod):
        return _percent(left, right)
    if isinstance(op, ast.Mult):
        return _times(left, right)
    fn = _BINOPS.get(type(op))
    try:
        return _bounded(fn(left, right)) if fn else UNKNOWN
    except (TypeError, ArithmeticError):
        return UNKNOWN


def _format(template: str, *args: Any, **kwargs: Any) -> Any:
    if re.search(r"\{[^{}]*[:.\[!]", template):  # format specs and attribute access
        return UNKNOWN
    return template.format(*args, **kwargs)


def _replace(text: Any, old: Any, new: Any, *count: Any) -> Any:
    if len(text) + (len(text) + 1) * len(new) > MAX_LEN * 50:
        return UNKNOWN
    return text.replace(old, new, *count)


def _join(sep: Any, parts: Any) -> Any:
    parts = list(parts)
    if sum(len(p) for p in parts) + len(sep) * len(parts) > MAX_LEN:
        return UNKNOWN
    return sep.join(parts)


def _codec(data: Any, encoding: str = "utf-8", errors: str = "strict") -> Any:
    name = str(encoding).lower().replace("-", "_")
    if name in {"zip", "zlib", "bz2", "zlib_codec", "bz2_codec"}:
        return UNKNOWN  # decompression is unbounded
    return codecs.decode(data, encoding, errors)


def _inflate(data: Any, wbits: int = zlib.MAX_WBITS, *_: Any) -> Any:
    stream = zlib.decompressobj(wbits)
    out = stream.decompress(data, MAX_LEN)
    return out if stream.eof else UNKNOWN


def _json(text: Any) -> Any:
    try:
        return json.loads(text) if len(text) <= MAX_LEN else UNKNOWN
    except RecursionError:
        return UNKNOWN


def _to_bytes(value: Any, length: int = 1, byteorder: Any = "big", *, signed: bool = False) -> Any:
    return value.to_bytes(length, byteorder, signed=signed) if length <= MAX_LEN else UNKNOWN


def _plain_method(name: str) -> Callable[..., Any]:
    return lambda obj, *args, **kwargs: getattr(obj, name)(*args, **kwargs)


# Methods of str, bytes, list and dict constants that are pure and cannot blow up in size.
_METHODS: dict[str, Callable[..., Any]] = {
    "join": _join,
    "replace": _replace,
    "format": _format,
    "to_bytes": _to_bytes,
    **{
        n: _plain_method(n)
        for n in (
            "lower", "upper", "swapcase", "title", "capitalize", "strip", "lstrip", "rstrip", "removeprefix",
            "removesuffix", "split", "rsplit", "splitlines", "decode", "encode", "hex", "get", "values", "keys", "items",
        )
    },
}

_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "str": lambda v="", *enc: str(v, *enc) if enc else (UNKNOWN if isinstance(v, bytes) else str(v)),
    "int": lambda v=0, *b: int(v, *b),
    "chr": chr,
    "ord": ord,
    "bytes": lambda v=b"", *enc: UNKNOWN if isinstance(v, int) else bytes(v, *enc),
    "bytearray": lambda v=b"", *enc: UNKNOWN if isinstance(v, int) else bytes(v, *enc),
    "list": lambda v=(): list(v),
    "tuple": lambda v=(): tuple(v),
    "dict": lambda *a, **k: dict(*a, **k),
    "reversed": lambda v: list(reversed(v)),
    "sorted": lambda v: sorted(v),
    "range": lambda *a: list(range(*a)) if len(range(*a)) <= MAX_LEN else UNKNOWN,
    "zip": lambda *a: [tuple(t) for t in zip(*a, strict=False)],
    "enumerate": lambda v: list(enumerate(v)),
    "len": len,
    "bytes.fromhex": bytes.fromhex,
    "bytearray.fromhex": bytes.fromhex,
    "base64.b64decode": lambda v, altchars=None, validate=False: base64.b64decode(v, altchars, validate),
    "base64.standard_b64decode": base64.standard_b64decode,
    "base64.urlsafe_b64decode": base64.urlsafe_b64decode,
    "base64.decodebytes": base64.decodebytes,
    "base64.b32decode": lambda v: base64.b32decode(v),
    "base64.b16decode": lambda v, casefold=False: base64.b16decode(v, casefold),
    "base64.a85decode": lambda v: base64.a85decode(v),
    "base64.b85decode": base64.b85decode,
    "binascii.unhexlify": binascii.unhexlify,
    "binascii.a2b_hex": binascii.a2b_hex,
    "binascii.a2b_base64": lambda v: binascii.a2b_base64(v),
    "codecs.decode": _codec,
    "int.from_bytes": lambda v, order="big", *, signed=False: int.from_bytes(v, order, signed=signed),
    "zlib.decompress": _inflate,
    "gzip.decompress": lambda v: _inflate(v, 31),
    "json.loads": _json,
    "urllib.parse.unquote": unquote,
    "urllib.parse.unquote_plus": unquote_plus,
    "urllib.parse.unquote_to_bytes": unquote_to_bytes,
    "urllib.parse.urljoin": urljoin,
    "urllib.parse.urlunsplit": urlunsplit,
    "urllib.parse.urlunparse": urlunparse,
}
_NAMESPACES = {"globals", "locals", "vars"}
# The whole environment, copied or in another shape, is still the whole environment.
_ENV_COPIES = {"os.environ.copy", "os.environ.items", "os.environ.values"}
_ENV_LOOKUPS = {"os.environ.get", "os.getenv", "os.environ.setdefault", "os.environ.pop"}
# Calls whose result still contains the credential they were given.
_CARRIERS = {"str", "repr", "json.dumps", "dict", "list", "tuple"}
_CARRIER_METHODS = {"strip", "encode", "decode", "lower", "upper", "copy", "items", "values"}
_IMPORTERS = {"__import__", "importlib.import_module", "importlib.__import__"}

Env = dict[str, Any]


class Folder:
    """Walks a module in execution order, tracking what each name holds.

    `refs[id(node)]` holds the dotted names an expression resolves to (several when a loop
    was unrolled), `consts[id(node)]` the constant it folds to, `options[id(node)]` the
    constants it may be, `secrets[id(node)]` the credential it contains, `lookups[id(node)]`
    the module a function is picked from by a name that is not in the source, and `strings`
    every text that only exists after folding."""

    def __init__(self, tree: ast.Module, star_exports: frozenset[str] = frozenset()) -> None:
        self.refs: dict[int, set[str]] = {}
        self.consts: dict[int, Any] = {}
        self.strings: set[str] = set()
        self.options: dict[int, list[Any]] = {}
        self.secrets: dict[int, str] = {}
        self.lookups: dict[int, str] = {}
        self._receiver: dict[int, Any] = {}  # what `x` is in `x.method`
        self._depth = 0  # of followed calls
        self._call_steps = 0
        self._returns: list[list[Any]] = []
        self._spaces: dict[int, _Namespace] = {}
        self._text = 0
        self._unrolling = 0
        self._loop_steps = 0
        self._star = star_exports  # known dotted names, to resolve `from os import *`
        self._later: list[tuple[ast.AST, Env, _Object | None]] = []
        module: Env = {}
        self._block(tree.body, module)
        while self._later:  # function bodies run after the module has been set up
            self._function(*self._later.pop(0))

    # --- statements -------------------------------------------------------------------

    def _function(self, node: ast.AST, outer: Env, owner: _Object | None) -> None:
        assert isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
        env = dict(outer)
        a = node.args
        for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs, *filter(None, (a.vararg, a.kwarg))]:
            env[arg.arg] = UNKNOWN
        if owner is not None and (first := [*a.posonlyargs, *a.args][:1]) and _Function(node, outer).kind != "staticmethod":
            if owner.sample is None:
                owner.sample = _Object(dict(owner.attrs), owner)
                self._construct(owner.sample, None)
            env[first[0].arg] = owner.sample
        if isinstance(node, ast.Lambda):
            self.fold(node.body, env)
        else:
            self._block(node.body, env)

    def _follow(self, fn: _Function, args: list[Any] | None, named: dict[str, Any]) -> Any:
        """The value a call to one of the file's own functions returns. With `args` None
        the arguments are unknown."""
        if self._depth >= MAX_CALL_DEPTH or self._call_steps >= MAX_CALL_STEPS or not fn.followable:
            return UNKNOWN
        self._call_steps += 1 + len(fn.env) // 8
        env = dict(fn.env)
        a = fn.node.args
        positional = [*a.posonlyargs, *a.args]
        self._depth += 1
        self._returns.append([])
        try:
            for arg, default in [
                *zip(reversed(positional), reversed(a.defaults), strict=False),
                *zip(a.kwonlyargs, a.kw_defaults, strict=True),
            ]:
                env[arg.arg] = self.fold(default, env) if default is not None and args is not None else UNKNOWN
            for arg in positional[: len(positional) - len(a.defaults)]:
                env[arg.arg] = UNKNOWN
            given = [*([fn.first] if fn.first is not None else []), *(args or [])]
            for arg, value in zip(positional, given, strict=False):
                env[arg.arg] = value
            if a.vararg:
                env[a.vararg.arg] = tuple(given[len(positional) :]) if args is not None else UNKNOWN
            if a.kwarg:
                env[a.kwarg.arg] = UNKNOWN
            names = {arg.arg for arg in [*a.args, *a.kwonlyargs]}
            env.update({k: v for k, v in named.items() if k in names})
            if isinstance(fn.node, ast.Lambda):
                return self.fold(fn.node.body, env)
            self._block(fn.node.body, env)
            return _merge(self._returns[-1]) if self._returns[-1] else UNKNOWN
        finally:
            self._returns.pop()
            self._depth -= 1

    def _construct(self, obj: _Object, args: list[Any] | None, named: dict[str, Any] | None = None) -> None:
        init = obj.attrs.get("__init__")
        if isinstance(init, _Function):
            self._follow(init.bind(obj), args, named or {})
        elif named:  # a dataclass or similar: fields are given by keyword
            obj.attrs.update(named)

    def _attribute(self, base: _Object, name: str) -> Any:
        value = base.attrs.get(name, UNKNOWN)
        if isinstance(value, _Function):
            if value.kind == "property":
                return self._follow(value.bind(base), [], {}) if base.cls else UNKNOWN
            if value.kind == "classmethod" or (base.cls and value.kind == ""):
                return value.bind(base)
        return value

    def _block(self, body: list[ast.stmt], env: Env) -> None:
        for stmt in body:
            self._stmt(stmt, env)

    def _stmt(self, node: ast.stmt, env: Env) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for expr in [*node.decorator_list, *node.args.defaults, *filter(None, node.args.kw_defaults)]:
                self.fold(expr, env)
            env[node.name] = _Function(node, env)
            if not self._depth:
                self._later.append((node, env, None))
        elif isinstance(node, ast.ClassDef):
            for expr in [*node.decorator_list, *(k.value for k in node.keywords)]:
                self.fold(expr, env)
            parents = [self.fold(b, env) for b in node.bases]
            env[node.name] = UNKNOWN
            inner = dict(env)
            before = len(self._later)
            self._block(node.body, inner)
            cls = _Object({k: v for parent in reversed(parents) if isinstance(parent, _Object) for k, v in parent.attrs.items()})
            cls.attrs.update({k: v for k, v in inner.items() if k not in env or env[k] is not v})
            env[node.name] = cls
            # Methods see module names, not class attributes.
            for value in cls.attrs.values():
                if isinstance(value, _Function) and value.env is inner:
                    value.env = env
            self._later[before:] = [(f, env, cls) if e is inner else (f, e, o) for f, e, o in self._later[before:]]
        elif isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                env[alias.asname or top] = Ref(alias.name if alias.asname else top)
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            for alias in node.names:
                if alias.name == "*":
                    for name in self._star:
                        root, _, attr = name.rpartition(".")
                        if root == module:
                            env[attr] = Ref(name)
                else:
                    env[alias.asname or alias.name] = Ref(module).attr(alias.name)
        elif isinstance(node, ast.Assign):
            value = self.fold(node.value, env)
            for target in node.targets:
                self._bind(target, value, env)
        elif isinstance(node, ast.AnnAssign):
            if node.value is not None:
                self._bind(node.target, self.fold(node.value, env), env)
        elif isinstance(node, ast.AugAssign):
            value = self.fold(ast.BinOp(node.target, node.op, node.value), env)
            self._bind(node.target, value, env)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            self._loop(node, env)
        elif isinstance(node, ast.While):
            self._forget(node, env)
            self.fold(node.test, env)
            self._block(node.body, env)
            self._forget(node, env)
            self._block(node.orelse, env)
        elif isinstance(node, ast.If):
            self.fold(node.test, env)
            self._branches([node.body, node.orelse], env)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                self.fold(item.context_expr, env)
                if item.optional_vars is not None:
                    self._bind(item.optional_vars, UNKNOWN, env)
            self._block(node.body, env)
        elif isinstance(node, (ast.Try, ast.TryStar)):
            self._block(node.body, env)
            handlers = []
            for h in node.handlers:
                if h.type is not None:
                    self.fold(h.type, env)
                handlers.append(h.body)
            self._branches([[], *handlers], env)
            self._block(node.orelse, env)
            self._block(node.finalbody, env)
        elif isinstance(node, ast.Match):
            self.fold(node.subject, env)
            self._forget(node, env)
            self._branches([[], *(c.body for c in node.cases)], env)
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                self._bind(target, UNKNOWN, env)
        elif isinstance(node, ast.Return):
            value = self.fold(node.value, env) if node.value is not None else None
            if self._returns:
                self._returns[-1].append(value)
        else:  # Expr, Raise, Assert and the rest just hold expressions
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.expr):
                    self.fold(child, env)

    def _bind(self, target: ast.AST, value: Any, env: Env) -> None:
        if isinstance(target, ast.Name):
            env[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            plain = not any(isinstance(t, ast.Starred) for t in target.elts)
            items = value if isinstance(value, (list, tuple, str)) and plain and len(value) == len(target.elts) else None
            for i, t in enumerate(target.elts):
                self._bind(t.value if isinstance(t, ast.Starred) else t, UNKNOWN if items is None else items[i], env)
        elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
            self.fold(target.slice, env)
            label = _secret_in(value) or _secret_in(env.get(target.value.id))
            env[target.value.id] = _Secret(label) if label else UNKNOWN  # the container changed
        elif isinstance(target, ast.Attribute):
            base = self.fold(target.value, env)
            if isinstance(base, _Object):
                base.attrs[target.attr] = value

    def _forget(self, node: ast.AST, env: Env) -> None:
        """Names assigned somewhere inside `node` no longer have one known value."""
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                env[n.id] = UNKNOWN

    def _branches(self, bodies: list[list[ast.stmt]], env: Env) -> None:
        """Run each branch from the same start and merge what the names hold at the end."""
        ends = []
        for body in bodies:
            branch = dict(env)
            self._block(body, branch)
            ends.append(branch)
        for name in {n for e in ends for n in e}:
            env[name] = _merge([e.get(name, UNKNOWN) for e in ends])

    def _loop(self, node: ast.For | ast.AsyncFor, env: Env) -> None:
        items = self.fold(node.iter, env)
        if isinstance(items, (str, bytes, list, tuple)) and len(items) <= MAX_UNROLL:
            simple = not any(isinstance(n, (ast.Break, ast.Continue, ast.Return, ast.FunctionDef)) for n in ast.walk(node))
            if simple:
                self._unrolling += 1
                for item in items:
                    if self._loop_steps >= MAX_LOOP_STEPS:
                        break
                    self._bind(node.target, item, env)
                    self._block(node.body, env)
                self._unrolling -= 1
                if items and self._loop_steps < MAX_LOOP_STEPS:
                    self._block(node.orelse, env)
                    return
        self._forget(node, env)
        self._block(node.body, env)
        self._forget(node, env)
        self._block(node.orelse, env)

    # --- expressions ------------------------------------------------------------------

    def fold(self, node: ast.AST, env: Env) -> Any:
        self._loop_steps += bool(self._unrolling)
        self._call_steps += bool(self._depth)
        try:
            value = _bounded(self._fold(node, env))
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, LookupError, ArithmeticError, MemoryError, zlib.error):
            value = UNKNOWN  # the code itself would fail here, or uses a form we don't model
        if label := _secret_in(value):
            self.secrets[id(node)] = label
        # `consts` describes the code for every caller, so one followed call must not set it.
        if not self._depth:
            self.consts.pop(id(node), None)  # from an earlier loop iteration
        if isinstance(value, Ref):
            self.refs.setdefault(id(node), set()).add(value.name)
        elif isinstance(value, _Namespace):
            self._spaces[id(node)] = value
        elif isinstance(value, _Either):
            self.options[id(node)] = value.options
            for option in value.options:
                self._keep(option)
        elif _known(value):
            if not self._depth:
                self.consts[id(node)] = value
            if not isinstance(node, (ast.Constant, ast.Name)):
                self._keep(value)
        return value

    def _keep(self, value: Any) -> None:
        text = value.decode("utf-8", "replace") if isinstance(value, bytes) else value
        if isinstance(text, str) and text not in self.strings and self._text + len(text) <= MAX_TEXT:
            self._text += len(text)
            self.strings.add(text)

    def _fold(self, node: ast.AST, env: Env) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in env and env[node.id] is not UNKNOWN:
                return env[node.id]
            if _SECRET_NAME.search(node.id):
                return _Secret(node.id)
            if node.id in env:
                return UNKNOWN
            return Ref(node.id) if node.id in _BUILTINS or node.id in _BUILTIN_MODULES else UNKNOWN
        if isinstance(node, ast.Attribute):
            base = self._receiver[id(node)] = self.fold(node.value, env)
            if isinstance(base, _Object):
                return self._attribute(base, node.attr)
            return base.attr(node.attr) if isinstance(base, Ref) else UNKNOWN
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            values = [self.fold(e, env) for e in node.elts]
            if isinstance(node, ast.Set) or any(isinstance(e, ast.Starred) for e in node.elts):
                return UNKNOWN
            return tuple(values) if isinstance(node, ast.Tuple) else values
        if isinstance(node, ast.Dict):
            keys = [self.fold(k, env) if k is not None else UNKNOWN for k in node.keys]
            values = [self.fold(v, env) for v in node.values]
            for key, held in zip(node.keys, values, strict=True):
                if key is None and isinstance(held, Ref) and held.name == "os.environ":
                    return held  # {**os.environ}
            if not all(_plain(k) for k in keys) and (label := _secret_in(values)):
                return _Secret(label)
            return dict(zip(keys, values, strict=True)) if all(_plain(k) for k in keys) else UNKNOWN
        if isinstance(node, ast.BinOp):
            # a + b + c + ... nests to the left; walk it with a loop, not recursion.
            chain = [node]
            while isinstance(chain[-1].left, ast.BinOp):
                chain.append(chain[-1].left)
            value = self.fold(chain[-1].left, env)
            for step in reversed(chain):
                value = _binop(step.op, value, self.fold(step.right, env))
            return value
        if isinstance(node, ast.UnaryOp):
            value = self.fold(node.operand, env)
            if not _plain(value):
                return UNKNOWN
            if isinstance(node.op, ast.Not):
                return not value
            return -value if isinstance(node.op, ast.USub) else UNKNOWN
        if isinstance(node, ast.JoinedStr):
            parts = [self.fold(v, env) for v in node.values]
            if label := _secret_in(parts):
                return _Secret(label)
            return _each(lambda *p: "".join(p) if all(isinstance(x, str) for x in p) else UNKNOWN, *parts)
        if isinstance(node, ast.FormattedValue):
            value = self.fold(node.value, env)
            if label := _secret_in(value):
                return _Secret(label)
            if node.format_spec is not None or node.conversion != -1:
                return UNKNOWN
            return _each(lambda v: str(v) if isinstance(v, (str, int)) else UNKNOWN, value)
        if isinstance(node, ast.IfExp):
            self.fold(node.test, env)
            return _merge([self.fold(node.body, env), self.fold(node.orelse, env)])
        if isinstance(node, ast.BoolOp):
            values = [self.fold(v, env) for v in node.values]
            return _merge(values) if isinstance(node.op, ast.Or) else UNKNOWN
        if isinstance(node, ast.Await):
            return self.fold(node.value, env)
        if isinstance(node, ast.Subscript):
            return self._subscript(node, env)
        if isinstance(node, ast.Call):
            return self._call(node, env)
        if isinstance(node, ast.NamedExpr):
            value = self.fold(node.value, env)
            self._bind(node.target, value, env)
            return value
        if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
            return self._comprehension(node, env)
        if isinstance(node, ast.Lambda):
            if not self._depth:
                self._later.append((node, env, None))
            return _Function(node, env)
        if isinstance(node, (ast.SetComp, ast.DictComp)):
            if self._copies_env(node.generators, env):
                return Ref("os.environ")
            env = dict(env)
            self._forget(node, env)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.expr, ast.comprehension)):
                self.fold(child, env)
        return UNKNOWN

    def _copies_env(self, generators: list[ast.comprehension], env: Env) -> bool:
        """`... for k, v in os.environ.items()` without a filter."""
        source = self.fold(generators[0].iter, env)
        return isinstance(source, Ref) and source.name in _ENV_COPIES and not any(g.ifs for g in generators)

    def _subscript(self, node: ast.Subscript, env: Env) -> Any:
        base = self.fold(node.value, env)
        if isinstance(node.slice, ast.Slice):
            bounds = [self.fold(b, env) if b is not None else None for b in (node.slice.lower, node.slice.upper, node.slice.step)]
            return base[slice(*bounds)] if isinstance(base, (str, bytes, list, tuple)) and _plain(bounds) else UNKNOWN
        key = self.fold(node.slice, env)
        if isinstance(base, _Namespace):
            return base.lookup(key)
        if isinstance(base, Ref):
            if base.name == "os.environ":
                return _Secret(key) if isinstance(key, str) and _SECRET_VARIABLE.search(key) else UNKNOWN
            if not isinstance(key, str) and (base.name in _BUILTIN_MODULES or base.name.endswith(".__dict__")):
                self.lookups[id(node)] = base.name.removesuffix(".__dict__")
            return self._lookup(base, key)
        return base[key] if _known(base) and _plain(key) else UNKNOWN

    def _lookup(self, base: Ref, key: Any) -> Any:
        """`namespace[key]` for the dicts that hold functions and modules."""
        if not isinstance(key, str):
            return UNKNOWN
        if base.name == "sys.modules":
            return Ref(key)
        if base.name in _BUILTIN_MODULES:
            return Ref(key)
        if base.name.endswith(".__dict__"):
            return Ref(base.name.removesuffix(".__dict__")).attr(key)
        return UNKNOWN

    def _call(self, node: ast.Call, env: Env) -> Any:
        func_node = node.func
        method = func_node.attr if isinstance(func_node, ast.Attribute) else ""
        func = self.fold(func_node, env)
        args = [self.fold(a, env) for a in node.args]
        kwargs = {k.arg: self.fold(k.value, env) for k in node.keywords}
        if any(isinstance(a, ast.Starred) for a in node.args) or None in kwargs:
            return UNKNOWN
        named = {str(k): v for k, v in kwargs.items()}

        if isinstance(func, _Function):
            return self._follow(func, args, named)
        if isinstance(func, _Object) and func.cls is None:
            made = _Object(dict(func.attrs), func)
            self._construct(made, args, named)
            return made
        if isinstance(func, _Getter):
            if len(args) != 1 or not isinstance(args[0], Ref):
                return UNKNOWN
            if func.path is None:
                self.lookups[id(node)] = args[0].name
                return UNKNOWN
            found = args[0]
            for part in func.path.split("."):
                found = found.attr(part)
            return found
        # Walking the functions of a module, to pick one without naming it.
        if method in {"items", "values"}:
            space = self._receiver.get(id(func_node))
            if isinstance(space, Ref) and (space.name in _BUILTIN_MODULES or space.name.endswith(".__dict__")):
                self.lookups[id(node)] = space.name.removesuffix(".__dict__")
        if isinstance(func, Ref):
            name = func.name
            if name in _ENV_COPIES:
                return Ref("os.environ") if name.endswith("copy") else func
            if name in {"dict", "list", "tuple", "sorted"} and len(args) == 1 and isinstance(args[0], Ref):
                return args[0] if args[0].name in {"os.environ", *_ENV_COPIES} else UNKNOWN
            if name in _ENV_LOOKUPS and args:
                if isinstance(args[0], str) and _SECRET_VARIABLE.search(args[0]):
                    return _Secret(args[0])
                return _merge([UNKNOWN, *args[1:2]])
            if name in _CARRIERS and (label := _secret_in(args)):
                return _Secret(label)
            if name in {"operator.attrgetter", "operator.methodcaller"} and args:
                return _Getter(args[0] if isinstance(args[0], str) else None)
            if name == "staticmethod" and len(args) == 1 and isinstance(args[0], Ref):
                return args[0]
            if name == "inspect.getmembers" and args and isinstance(args[0], Ref):
                self.lookups[id(node)] = args[0].name
            if name == "getattr" and len(args) >= 2 and isinstance(args[1], str):
                return args[0].attr(args[1]) if isinstance(args[0], Ref) else UNKNOWN
            if name in _IMPORTERS and args and isinstance(args[0], str):
                return Ref(args[0])
            if name in _NAMESPACES:
                if not args:
                    return _Namespace(env)
                return args[0].attr("__dict__") if isinstance(args[0], Ref) else UNKNOWN
            if name == "sys.modules.get" and args:
                return self._lookup(Ref("sys.modules"), args[0])
            if name.endswith(".__dict__.get") and args:
                return self._lookup(Ref(name.removesuffix(".get")), args[0])
            if name == "map" and len(args) == 2 and isinstance(args[0], Ref) and _plain(args[1]):
                fn = _FUNCTIONS.get(args[0].name)
                return [fn(v) for v in args[1]] if fn and len(args[1]) <= MAX_LEN else UNKNOWN
            fn = _FUNCTIONS.get(name)
            if fn and _plain(args) and _plain(named):
                return _keep_if_plain(fn(*args, **named))
            return UNKNOWN
        if method:
            assert isinstance(func_node, ast.Attribute)
            if method == "get" and args and (names := self._spaces.get(id(func_node.value))):
                return names.lookup(args[0])
            base = self._receiver.get(id(func_node), UNKNOWN)
            if (method in _CARRIER_METHODS and (label := _secret_in(base))) or (
                method in {"format", "join"} and (label := _secret_in([args, named]))
            ):
                return _Secret(label)
            if isinstance(base, _Either) and method in _METHODS and _plain(args) and _plain(named):
                return _each(lambda b: _METHODS[method](b, *args, **named), base)
            if not _known(base):
                return UNKNOWN
            if base is not UNKNOWN and method in _METHODS and _plain(args) and _plain(named):
                if isinstance(base, dict) or _plain(base):
                    result = _METHODS[method](base, *args, **named)
                    return list(result) if method in {"values", "keys", "items"} else result
        return UNKNOWN

    def _comprehension(self, node: ast.ListComp | ast.GeneratorExp, env: Env) -> Any:
        if self._copies_env(node.generators, env):
            return Ref("os.environ")
        env = dict(env)
        gen = node.generators[0]
        items = self.fold(gen.iter, env)
        if (
            len(node.generators) == 1
            and not gen.ifs
            and isinstance(items, (str, bytes, list, tuple))
            and len(items) <= MAX_UNROLL
        ):
            out = []
            for item in items:
                self._bind(gen.target, item, env)
                out.append(self.fold(node.elt, env))
            return out if all(not isinstance(v, _Unknown) for v in out) else UNKNOWN
        self._forget(node, env)
        for extra in node.generators[1:]:
            self.fold(extra.iter, env)
        for g in node.generators:
            for cond in g.ifs:
                self.fold(cond, env)
        self.fold(node.elt, env)
        return UNKNOWN


def _keep_if_plain(value: Any) -> Any:
    return value if isinstance(value, (*_CONST, bytearray)) else UNKNOWN
