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
import re
from collections.abc import Callable
from typing import Any

MAX_LEN = 20_000  # characters or items in any folded value
MAX_UNROLL = 512  # iterations of one loop
MAX_LOOP_STEPS = 100_000  # folded nodes per file while unrolling loops
MAX_TEXT = 5_000_000  # total characters kept in `strings`
_BUILTINS = frozenset(dir(builtins))
_BUILTIN_MODULES = {"builtins", "__builtins__", "__builtin__"}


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


UNKNOWN = _Unknown()
_CONST = (str, bytes, int, float, bool, type(None), list, tuple, dict)


def _known(value: Any) -> bool:
    return not isinstance(value, (_Unknown, _Namespace, Ref))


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
    if not isinstance(value, (*_CONST, _Namespace, Ref)):
        return UNKNOWN
    if isinstance(value, (str, bytes, list, tuple, dict)) and len(value) > MAX_LEN:
        return UNKNOWN
    if isinstance(value, int) and abs(value) >= 1 << 64:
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


def _plain_method(name: str) -> Callable[..., Any]:
    return lambda obj, *args, **kwargs: getattr(obj, name)(*args, **kwargs)


# Methods of str, bytes, list and dict constants that are pure and cannot blow up in size.
_METHODS: dict[str, Callable[..., Any]] = {
    "join": _join,
    "replace": _replace,
    "format": _format,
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
}
_NAMESPACES = {"globals", "locals", "vars"}
_IMPORTERS = {"__import__", "importlib.import_module", "importlib.__import__"}

Env = dict[str, Any]


class Folder:
    """Walks a module in execution order, tracking what each name holds.

    `refs[id(node)]` holds the dotted names an expression resolves to (several when a loop
    was unrolled), `consts[id(node)]` the constant it folds to, and `strings` every text
    that only exists after folding."""

    def __init__(self, tree: ast.Module, star_exports: frozenset[str] = frozenset()) -> None:
        self.refs: dict[int, set[str]] = {}
        self.consts: dict[int, Any] = {}
        self.strings: set[str] = set()
        self._spaces: dict[int, _Namespace] = {}
        self._text = 0
        self._unrolling = 0
        self._loop_steps = 0
        self._star = star_exports  # known dotted names, to resolve `from os import *`
        self._later: list[tuple[ast.AST, Env]] = []
        module: Env = {}
        self._block(tree.body, module)
        while self._later:  # function bodies run after the module has been set up
            node, outer = self._later.pop(0)
            self._function(node, outer)

    # --- statements -------------------------------------------------------------------

    def _function(self, node: ast.AST, outer: Env) -> None:
        assert isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
        env = dict(outer)
        a = node.args
        for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs, *filter(None, (a.vararg, a.kwarg))]:
            env[arg.arg] = UNKNOWN
        if isinstance(node, ast.Lambda):
            self.fold(node.body, env)
        else:
            self._block(node.body, env)

    def _block(self, body: list[ast.stmt], env: Env) -> None:
        for stmt in body:
            self._stmt(stmt, env)

    def _stmt(self, node: ast.stmt, env: Env) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for expr in [*node.decorator_list, *node.args.defaults, *filter(None, node.args.kw_defaults)]:
                self.fold(expr, env)
            env[node.name] = UNKNOWN
            self._later.append((node, env))
        elif isinstance(node, ast.ClassDef):
            for expr in [*node.decorator_list, *node.bases, *(k.value for k in node.keywords)]:
                self.fold(expr, env)
            env[node.name] = UNKNOWN
            inner = dict(env)
            before = len(self._later)
            self._block(node.body, inner)
            # Methods see module names, not class attributes.
            self._later[before:] = [(f, env if e is inner else e) for f, e in self._later[before:]]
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
        else:  # Expr, Return, Raise, Assert and the rest just hold expressions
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
            env[target.value.id] = UNKNOWN  # the container changed

    def _forget(self, node: ast.AST, env: Env) -> None:
        """Names assigned somewhere inside `node` no longer have one known value."""
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                env[n.id] = UNKNOWN

    def _branches(self, bodies: list[list[ast.stmt]], env: Env) -> None:
        """Run each branch from the same start. Where they disagree, a function reference
        wins over a constant (it may be the dangerous path), otherwise it is unknown."""
        ends = []
        for body in bodies:
            branch = dict(env)
            self._block(body, branch)
            ends.append(branch)
        for name in {n for e in ends for n in e}:
            values = [e.get(name, UNKNOWN) for e in ends]
            first = values[0]
            if all(v is first for v in values):
                env[name] = first
            else:
                env[name] = next((v for v in values if isinstance(v, Ref)), UNKNOWN)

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
        try:
            value = _bounded(self._fold(node, env))
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, LookupError, ArithmeticError, MemoryError):
            value = UNKNOWN  # the code itself would fail here, or uses a form we don't model
        self.consts.pop(id(node), None)  # from an earlier loop iteration
        if isinstance(value, Ref):
            self.refs.setdefault(id(node), set()).add(value.name)
        elif isinstance(value, _Namespace):
            self._spaces[id(node)] = value
        elif _known(value):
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
            if node.id in env:
                return env[node.id]
            return Ref(node.id) if node.id in _BUILTINS or node.id in _BUILTIN_MODULES else UNKNOWN
        if isinstance(node, ast.Attribute):
            base = self.fold(node.value, env)
            return base.attr(node.attr) if isinstance(base, Ref) else UNKNOWN
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            values = [self.fold(e, env) for e in node.elts]
            if isinstance(node, ast.Set) or any(isinstance(e, ast.Starred) for e in node.elts):
                return UNKNOWN
            return tuple(values) if isinstance(node, ast.Tuple) else values
        if isinstance(node, ast.Dict):
            keys = [self.fold(k, env) if k is not None else UNKNOWN for k in node.keys]
            values = [self.fold(v, env) for v in node.values]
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
            return "".join(parts) if all(isinstance(p, str) for p in parts) else UNKNOWN
        if isinstance(node, ast.FormattedValue):
            value = self.fold(node.value, env)
            if node.format_spec is not None or node.conversion != -1 or not isinstance(value, (str, int)):
                return UNKNOWN
            return str(value)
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
            self._later.append((node, env))
            return UNKNOWN
        if isinstance(node, (ast.SetComp, ast.DictComp)):
            env = dict(env)
            self._forget(node, env)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.expr, ast.comprehension)):
                self.fold(child, env)
        return UNKNOWN

    def _subscript(self, node: ast.Subscript, env: Env) -> Any:
        base = self.fold(node.value, env)
        if isinstance(node.slice, ast.Slice):
            bounds = [self.fold(b, env) if b is not None else None for b in (node.slice.lower, node.slice.upper, node.slice.step)]
            return base[slice(*bounds)] if isinstance(base, (str, bytes, list, tuple)) and _plain(bounds) else UNKNOWN
        key = self.fold(node.slice, env)
        if isinstance(base, _Namespace):
            return base.lookup(key)
        if isinstance(base, Ref):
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

        if isinstance(func, Ref):
            name = func.name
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
            if method == "get" and args and (space := self._spaces.get(id(func_node.value))):
                return space.lookup(args[0])
            base = self.consts.get(id(func_node.value), UNKNOWN)
            if base is not UNKNOWN and method in _METHODS and _plain(args) and _plain(named):
                if isinstance(base, dict) or _plain(base):
                    result = _METHODS[method](base, *args, **named)
                    return list(result) if method in {"values", "keys", "items"} else result
        return UNKNOWN

    def _comprehension(self, node: ast.ListComp | ast.GeneratorExp, env: Env) -> Any:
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
