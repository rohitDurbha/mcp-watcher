"""Static extraction of MCP tools from Python source using ``ast``."""

from __future__ import annotations

import ast
import copy
import inspect
import io
import re
import tokenize
import warnings

from ..models import ParamText
from . import manifest
from .common import MAX_DEPTH, Resolved, Scope, concat, dedent, unresolved, valid_utf8
from .found import Found

LANGUAGE = "python"
SUFFIXES = (".py",)
_DEFINITIONS = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
_TOOL_CTORS = {"Tool", "MCPTool", "McpTool"}


def _parse(source: bytes | str) -> ast.Module | None:
    try:
        with warnings.catch_warnings():  # untrusted code is full of invalid escape sequences
            warnings.simplefilter("ignore", SyntaxWarning)
            return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def parse(source: bytes) -> ast.Module | None:
    module = _parse(source)
    if module is None and b"except" in source:
        newer = _parenthesize_excepts(source)
        if newer is not None:
            module = _parse(newer)
    return module


def _parenthesize_excepts(source: bytes) -> str | None:
    """Rewrite ``except A, B:`` from Python 3.14 as ``except (A, B):`` for older parsers.

    Only the brackets are added, so every line keeps its number. Returns None when no
    clause needs them or the tokenizer cannot read the file.
    """
    try:
        encoding = tokenize.detect_encoding(io.BytesIO(source).readline)[0]
        lines = source.decode(encoding).splitlines(keepends=True)
        tokens = list(tokenize.generate_tokens(io.StringIO("".join(lines)).readline))
    except (SyntaxError, UnicodeDecodeError, LookupError, tokenize.TokenError):
        return None
    inserts: list[tuple[int, int, str]] = []
    for i, tok in enumerate(tokens):
        if tok.type != tokenize.NAME or tok.string != "except":
            continue
        j = i + 1
        if j < len(tokens) and tokens[j].string == "*":
            j += 1
        start, depth, comma = j, 0, False
        while j < len(tokens):
            t = tokens[j]
            if t.type == tokenize.OP and t.string in "([{":
                depth += 1
            elif t.type == tokenize.OP and t.string in ")]}":
                depth -= 1
            elif depth == 0 and t.string == ",":
                comma = True
            elif depth == 0 and (t.string in (":", "as") or t.type == tokenize.NEWLINE):
                break
            j += 1
        if comma and j < len(tokens) and tokens[j].string == ":" and j > start:
            inserts.append((*tokens[start].start, "("))
            inserts.append((*tokens[j].start, ")"))
    if not inserts:
        return None
    for row, col, mark in sorted(inserts, reverse=True):
        line = lines[row - 1]
        lines[row - 1] = line[:col] + mark + line[col:]
    return "".join(lines)


def constants(module: ast.Module) -> dict[str, ast.expr]:
    out: dict[str, ast.expr] = {}
    for stmt in module.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target, value = stmt.targets[0], stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            target, value = stmt.target, stmt.value
        else:
            continue
        if isinstance(target, ast.Name):
            out[target.id] = value
    for stmt in module.body:  # functions and classes too, for docstrings and model fields
        if isinstance(stmt, _DEFINITIONS):
            out.setdefault(stmt.name, stmt)
    return out


def resolve(node: ast.AST, scope: Scope, depth: int = 0) -> Resolved:
    if depth > MAX_DEPTH:
        return unresolved(ast.unparse(node))
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, True
    if isinstance(node, ast.JoinedStr):
        parts: list[Resolved] = []
        for value in node.values:
            if isinstance(value, ast.FormattedValue):
                text, ok = resolve(value.value, scope, depth + 1)
                parts.append((text, True) if ok else unresolved(ast.unparse(value.value)))
            else:
                parts.append(resolve(value, scope, depth + 1))
        return concat(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        # A chain of plus signs is one level deep, however many literals it joins.
        rights = []
        while isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            rights.append(node.right)
            node = node.left
        return concat([resolve(part, scope, depth + 1) for part in [node, *reversed(rights)]])
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        return _percent(node, scope, depth)
    if isinstance(node, ast.Name):
        hit = scope.lookup(node.id)
        if hit is None:
            return unresolved(node.id)
        target, target_scope = hit
        if isinstance(target, _DEFINITIONS):
            return unresolved(node.id)
        return resolve(target, target_scope, depth + 1)
    if isinstance(node, ast.Call):
        return _resolve_call(node, scope, depth)
    return unresolved(ast.unparse(node))


# Plain conversions with a small width, so a hostile width such as %9999999s is never built.
_SAFE_SPEC = re.compile(r"%[-+ #0]{0,4}\d{0,3}(?:\.\d{0,3})?[sdirfgeEc%]")
_ANY_SPEC = re.compile(r"%[^a-zA-Z%]*[a-zA-Z%]?")


def _percent(node: ast.BinOp, scope: Scope, depth: int) -> Resolved:
    """``"text %s" % value`` when the format and every value are known strings."""
    template, ok = resolve(node.left, scope, depth + 1)
    right = node.right
    values = right.elts if isinstance(right, ast.Tuple) else [right]
    parts = [resolve(v, scope, depth + 1) for v in values]
    specs = _ANY_SPEC.findall(template) if ok else []
    if not ok or not all(p_ok for _, p_ok in parts) or not specs:
        return unresolved(ast.unparse(node))
    if not all(_SAFE_SPEC.fullmatch(spec) for spec in specs):
        return unresolved(ast.unparse(node))
    try:
        return template % tuple(text for text, _ in parts), True
    except (TypeError, ValueError):
        return unresolved(ast.unparse(node))


def _resolve_call(node: ast.Call, scope: Scope, depth: int) -> Resolved:
    func = node.func
    if isinstance(func, ast.Attribute) and func.attr == "join" and len(node.args) == 1:
        sep = resolve(func.value, scope, depth + 1)
        arg = node.args[0]
        if isinstance(arg, ast.List | ast.Tuple):
            items = [resolve(e, scope, depth + 1) for e in arg.elts]
            return sep[0].join(t for t, _ in items), sep[1] and all(ok for _, ok in items)
    if isinstance(func, ast.Attribute) and func.attr == "strip" and not node.args:
        text, ok = resolve(func.value, scope, depth + 1)
        return text.strip(), ok
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
    if name == "dedent" and len(node.args) == 1:
        text, ok = resolve(node.args[0], scope, depth + 1)
        return dedent(text), ok
    return unresolved(ast.unparse(node))


def _keyword(call: ast.Call, *names: str) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg in names:
            return kw.value
    return None


def _is_tool_decorator(dec: ast.expr) -> ast.Call | bool:
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Attribute) and target.attr == "tool":
        return dec if isinstance(dec, ast.Call) else True
    return False


def _called(node: ast.AST) -> str | None:
    """Last part of a dotted name, so ``t.Annotated`` and ``Annotated`` read the same."""
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)


def _field_description(node: ast.AST | None, scope: Scope, depth: int = 0) -> Resolved | None:
    """Description in an annotation or default, also behind an alias defined elsewhere."""
    if node is None or depth > MAX_DEPTH:
        return None
    for sub in ast.walk(node):
        if isinstance(sub, ast.Subscript) and _called(sub.value) == "Annotated":
            extras = sub.slice.elts[1:] if isinstance(sub.slice, ast.Tuple) else []
            for extra in extras:  # FastMCP reads a plain string here as the description
                if isinstance(extra, ast.JoinedStr) or (
                    isinstance(extra, ast.Constant) and isinstance(extra.value, str)
                ):
                    return resolve(extra, scope)
        if isinstance(sub, ast.Call):
            fname = sub.func.attr if isinstance(sub.func, ast.Attribute) else None
            fname = fname or getattr(sub.func, "id", None)
            desc = _keyword(sub, "description")
            if fname == "Field" and desc is not None:
                return resolve(desc, scope)
    for sub in ast.walk(node):
        hit = scope.lookup(sub.id) if isinstance(sub, ast.Name) else None
        if hit is not None and not isinstance(hit[0], _DEFINITIONS):
            found = _field_description(hit[0], hit[1], depth + 1)
            if found is not None:
                return found
    return None


def _is_model(cls: ast.ClassDef, scope: Scope, depth: int = 0) -> bool:
    for base in cls.bases:
        if _called(base) == "BaseModel":
            return True
        hit = scope.lookup(base.id) if isinstance(base, ast.Name) else None
        known = hit is not None and isinstance(hit[0], ast.ClassDef) and depth < MAX_DEPTH
        if known and _is_model(hit[0], hit[1], depth + 1):
            return True
    return False


def _model_params(
    node: ast.AST | None, scope: Scope, parent: str | None, seen: set[int]
) -> list[ParamText]:
    """Docstring and field descriptions of every pydantic model named inside ``node``.

    Pydantic copies both into the JSON schema, so the assistant reads them.
    """
    out: list[ParamText] = []
    for sub in ast.walk(node) if node is not None else ():
        hit = scope.lookup(sub.id) if isinstance(sub, ast.Name) else None
        if hit is None or id(hit[0]) in seen or isinstance(hit[0], ast.Constant):
            continue
        target, home = hit
        seen.add(id(target))
        if not isinstance(target, _DEFINITIONS):
            out.extend(_model_params(target, home, parent, seen))  # an alias of a model
        elif isinstance(target, ast.ClassDef) and _is_model(target, home):
            doc = inspect.cleandoc(ast.get_docstring(target, clean=False) or "")
            if doc:
                out.append(ParamText(parent, doc))
            out.extend(_model_fields(target, home, seen))
    return out


def _model_fields(cls: ast.ClassDef, scope: Scope, seen: set[int]) -> list[ParamText]:
    out: list[ParamText] = []
    for base in cls.bases:  # inherited fields come first, as in the schema
        hit = scope.lookup(base.id) if isinstance(base, ast.Name) else None
        if hit and isinstance(hit[0], ast.ClassDef) and id(hit[0]) not in seen:
            seen.add(id(hit[0]))
            out.extend(_model_fields(hit[0], hit[1], seen))
    for stmt in cls.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            found = _field_description(stmt.annotation, scope) or _field_description(
                stmt.value, scope
            )
            if found:
                out.append(ParamText(stmt.target.id, found[0]))
            out.extend(_model_params(stmt.annotation, scope, stmt.target.id, seen))
    return out


def _function_params(fn: ast.FunctionDef | ast.AsyncFunctionDef, scope: Scope) -> list[ParamText]:
    a = fn.args
    positional = a.posonlyargs + a.args
    defaults: dict[str, ast.expr] = {}
    for arg, default in zip(
        positional[len(positional) - len(a.defaults) :], a.defaults, strict=True
    ):
        defaults[arg.arg] = default
    for arg, default in zip(a.kwonlyargs, a.kw_defaults, strict=True):
        if default is not None:
            defaults[arg.arg] = default
    out = []
    for arg in positional + a.kwonlyargs:
        found = _field_description(arg.annotation, scope) or _field_description(
            defaults.get(arg.arg), scope
        )
        if found:
            out.append(ParamText(arg.arg, found[0]))
        out.extend(_model_params(arg.annotation, scope, arg.arg, set()))
    return out


def _schema_params(
    node: ast.AST | None, scope: Scope, parent: str | None = None, depth: int = 0
) -> list[ParamText]:
    if depth > MAX_DEPTH:
        return []
    if isinstance(node, ast.Name):
        hit = scope.lookup(node.id)
        return _schema_params(hit[0], hit[1], parent, depth + 1) if hit else []
    if isinstance(node, ast.Call) and _called(node.func) in ("model_json_schema", "schema"):
        model = node.func.value if isinstance(node.func, ast.Attribute) else None
        return _model_params(model, scope, parent, set()) if isinstance(model, ast.Name) else []
    if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Dict):
        # A small helper such as _obj({...}) that wraps the properties of a schema.
        return _schema_params(node.args[0], scope, parent, depth + 1)
    if isinstance(node, ast.BoolOp):  # ``props or {}`` in a helper that fills a schema
        return [p for v in node.values for p in _schema_params(v, scope, parent, depth + 1)]
    if not isinstance(node, ast.Dict):
        return []
    out = []
    for key, value in zip(node.keys, node.values, strict=True):
        if key is None:  # ``{**SHARED, **required}`` spreads more properties into a schema
            out.extend(_schema_params(value, scope, parent, depth + 1))
            continue
        if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
            continue
        if key.value == "required" and parent != "properties":
            continue  # a list of names, even when built as ``list(props)`` from the properties
        if key.value == "description" and parent != "properties":
            out.append(ParamText(parent, resolve(value, scope)[0]))
        elif isinstance(value, ast.Dict | ast.Name | ast.Call | ast.BoolOp):
            out.extend(_schema_params(value, scope, key.value, depth + 1))
    return out


def _from_function(
    fn: ast.FunctionDef | ast.AsyncFunctionDef | None,
    fn_name: str,
    call: ast.Call | None,
    line: int,
    pattern: str,
    scope: Scope,
    fn_scope: Scope | None = None,
) -> Found:
    """Build a tool from a function plus optional overrides.

    Overrides on ``call`` resolve in ``scope`` (the calling file). The docstring and
    parameter descriptions belong to ``fn_scope`` when the function lives elsewhere.
    """
    name_node = _keyword(call, "name") if call else None
    desc_node = _keyword(call, "description") if call else None
    name = resolve(name_node, scope)[0] if name_node else fn_name
    if desc_node is not None:
        desc = resolve(desc_node, scope)
    elif fn is not None:
        desc = (inspect.cleandoc(ast.get_docstring(fn, clean=False) or ""), True)
    else:
        desc = ("", False)  # function lives somewhere we could not follow
    params = _function_params(fn, fn_scope or scope) if fn is not None else []
    return Found(line, pattern, name, *desc, params)


def _registration(node: ast.Call) -> tuple[ast.Call, ast.expr] | None:
    """The config call and the function argument of a call that registers a function."""
    func = node.func
    if isinstance(func, ast.Call) and _is_tool_decorator(func.func) and not func.args:
        config = func  # mcp.tool(...)(fn): overrides live on the inner call
    elif isinstance(func, ast.Attribute) and func.attr in ("tool", "add_tool"):
        config = node
    else:
        return None
    if not node.args:
        return None
    return config, node.args[0]


def _function(
    node: ast.expr, scope: Scope
) -> tuple[ast.FunctionDef | ast.AsyncFunctionDef, Scope] | None:
    """A function named directly or as ``module.function``."""
    if isinstance(node, ast.Name):
        hit = scope.lookup(node.id)
    elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        hit = scope.lookup(node.attr)
    else:
        return None
    if hit and isinstance(hit[0], ast.FunctionDef | ast.AsyncFunctionDef):
        return hit[0], hit[1]
    return None


def _table(node: ast.AST, scope: Scope, depth: int = 0) -> list[tuple[ast.expr, Scope]] | None:
    """Items of a literal list or tuple, also behind constants and ``*`` unpacking."""
    if depth > MAX_DEPTH:
        return None
    if isinstance(node, ast.List | ast.Tuple | ast.Set):
        out: list[tuple[ast.expr, Scope]] = []
        for item in node.elts:
            if isinstance(item, ast.Starred):
                inner = _table(item.value, scope, depth + 1)
                if inner is None:
                    return None
                out.extend(inner)
            else:
                out.append((item, scope))
        return out
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "items"
        and not node.args
        and not node.keywords
    ):
        return _dict_items(node.func.value, scope, depth + 1)
    hit = None
    if isinstance(node, ast.Name):
        hit = scope.lookup(node.id)
    elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        hit = scope.lookup(node.attr)
    if hit is None or isinstance(hit[0], _DEFINITIONS):
        return None
    return _table(hit[0], hit[1], depth + 1)


def _dict_items(node: ast.AST, scope: Scope, depth: int) -> list[tuple[ast.expr, Scope]] | None:
    """``TABLE.items()`` of a literal dict, as ``(key, value)`` tuples."""
    if depth > MAX_DEPTH:
        return None
    if isinstance(node, ast.Name):
        hit = scope.lookup(node.id)
        if hit is None or not isinstance(hit[0], ast.Dict):
            return None
        node, scope = hit
    if not isinstance(node, ast.Dict) or any(k is None for k in node.keys):
        return None  # ``**more`` hides some of the items
    out: list[tuple[ast.expr, Scope]] = []
    for key, value in zip(node.keys, node.values, strict=True):
        pair = ast.Tuple(elts=[key, value], ctx=ast.Load())
        out.append((ast.copy_location(pair, key), scope))
    return out


def _loop(
    node: ast.AST, name: str, parents: dict[int, ast.AST]
) -> tuple[ast.For, dict[str, int | None]] | None:
    """The innermost ``for`` loop in the same function whose target binds ``name``."""
    child, current = node, parents.get(id(node))
    while current is not None and not isinstance(current, _DEFINITIONS | ast.Lambda):
        if isinstance(current, ast.For | ast.AsyncFor) and child is not current.iter:
            target = current.target
            if isinstance(target, ast.Name):
                names: dict[str, int | None] = {target.id: None}
            elif isinstance(target, ast.Tuple | ast.List):
                names = {e.id: i for i, e in enumerate(target.elts) if isinstance(e, ast.Name)}
            else:
                names = {}
            if name in names:
                return current, names
        child, current = current, parents.get(id(current))
    return None


def _overrides(config: ast.Call, bound: dict[str, ast.expr | None]) -> ast.Call:
    """Name and description overrides, with loop names replaced by their item."""
    keywords = []
    for kw in config.keywords:
        if kw.arg not in ("name", "description"):
            continue
        value: ast.expr | None = kw.value
        if isinstance(value, ast.Name) and value.id in bound:
            value = bound[value.id]
        elif any(isinstance(n, ast.Name) and n.id in bound for n in ast.walk(kw.value)):
            value = None  # computed from the loop item, so the function's own text is used
        if value is not None:
            keywords.append(ast.keyword(arg=kw.arg, value=value))
    return ast.Call(func=config.func, args=[], keywords=keywords)


def _from_loop(
    node: ast.Call,
    config: ast.Call,
    arg: ast.Name,
    loop: tuple[ast.For, dict[str, int | None]],
    scope: Scope,
) -> list[Found] | None:
    """``for fn, hints in TABLE: mcp.add_tool(fn, ...)`` over a table known statically."""
    for_node, names = loop
    items = _table(for_node.iter, scope)
    if items is None:
        return None
    found = []
    for item, home in items:
        bound: dict[str, ast.expr | None] = {}
        for var, index in names.items():
            if index is None:
                bound[var] = item
            elif isinstance(item, ast.Tuple | ast.List) and index < len(item.elts):
                bound[var] = item.elts[index]
            else:
                bound[var] = None
        target = bound.get(arg.id)
        if target is None:
            continue
        hit = _function(target, home)
        if isinstance(target, ast.Constant) and isinstance(target.value, str):
            name = target.value  # add_tool(name, handler, ...) in the low-level server
        else:
            name = ast.unparse(target).split(".")[-1]
        fn, fn_scope = hit if hit else (None, home)
        found.append(
            _from_function(
                fn, name, _overrides(config, bound), node.lineno, "fastmcp.loop", home, fn_scope
            )
        )
    return found or None  # a table with no usable item keeps the placeholder


def _passed_names(node: ast.AST, depth: int = 0) -> list[ast.Name]:
    """Names that a call passes on as positional arguments, such as ``fn`` in ``wrap(fn, root)``."""
    if not isinstance(node, ast.Call) or depth >= MAX_DEPTH:
        return []
    out: list[ast.Name] = []
    for arg in node.args:
        out.extend([arg] if isinstance(arg, ast.Name) else _passed_names(arg, depth + 1))
    return out


def _registered_function(node: ast.Call, scope: Scope, parents: dict[int, ast.AST]) -> list[Found]:
    """``mcp.tool()(fn)``, ``mcp.tool(fn, name=...)`` and ``mcp.add_tool(fn, ...)``.

    A function wrapped as it is registered, as in ``mcp.tool()(wrap(fn))``, counts only
    inside a loop over a known table, where exactly one passed name is the loop name.
    """
    registration = _registration(node)
    assert registration is not None
    config, arg = registration
    if not isinstance(arg, ast.Name):
        looped = [(n, hit) for n in _passed_names(arg) if (hit := _loop(node, n.id, parents))]
        if len({n.id for n, _ in looped}) != 1:
            return []
        return _from_loop(node, config, looped[0][0], looped[0][1], scope) or []
    loop = _loop(node, arg.id, parents)
    if loop is not None:  # a loop name, never a function that happens to share it
        looped = _from_loop(node, config, arg, loop, scope)
        if looped is not None:
            return looped
        hit = None
    else:
        hit = _function(arg, scope)
    fn, fn_scope = hit if hit else (None, scope)
    return [_from_function(fn, arg.id, config, node.lineno, "fastmcp.call", scope, fn_scope)]


def _carries(node: ast.AST, carriers: set[str], depth: int = 0) -> bool:
    """A carrier name, or a call that wraps one as its first argument, as ``audit(guard(fn))``."""
    if isinstance(node, ast.Name):
        return node.id in carriers
    if isinstance(node, ast.Call) and node.args and depth < MAX_DEPTH:
        return _carries(node.args[0], carriers, depth + 1)
    return False


def _registers_param(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[ast.Call, ast.Call, str] | None:
    """A function that registers its only positional parameter or a wrapper around it.

    The parameter counts when it reaches the registering call directly, through a
    ``functools.wraps`` wrapper, through a name assigned from it, or through calls that
    pass it on. Returns the registering call, its config call and the parameter name.
    """
    positional = fn.args.posonlyargs + fn.args.args
    if len(positional) != 1 or (
        fn.decorator_list and any(_is_tool_decorator(d) for d in fn.decorator_list)
    ):
        return None
    param = positional[0].arg
    carriers = {param}
    assigned: list[tuple[str, ast.expr]] = []
    for sub in ast.walk(fn):
        if isinstance(sub, ast.FunctionDef | ast.AsyncFunctionDef) and sub is not fn:
            for dec in sub.decorator_list:
                if (
                    isinstance(dec, ast.Call)
                    and _called(dec.func) == "wraps"
                    and dec.args
                    and isinstance(dec.args[0], ast.Name)
                    and dec.args[0].id == param
                ):
                    carriers.add(sub.name)
        elif isinstance(sub, ast.Assign):
            assigned.extend((t.id, sub.value) for t in sub.targets if isinstance(t, ast.Name))
    grown = True
    while grown:  # ``target = func`` and later ``target = guard(func)``
        grown = False
        for name, value in assigned:
            if name not in carriers and _carries(value, carriers):
                carriers.add(name)
                grown = True
    for sub in ast.walk(fn):
        if isinstance(sub, ast.Call):
            registration = _registration(sub)
            if registration and _carries(registration[1], carriers):
                return sub, registration[0], param
    return None


def _own_decorator(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, called: bool
) -> tuple[ast.Call, ast.Call, str] | None:
    """A project's decorator that registers the function it decorates.

    Used bare as ``@tool``, the decorator itself or an inner function it returns does the
    registering. Used with options as ``@tool(...)``, an inner function that the decorator
    returns does it. Returns the registering call, its config call and the parameter name.
    """
    if not called:
        hit = _registers_param(fn)
        if hit is not None or len(fn.args.posonlyargs + fn.args.args) != 1:
            return hit
    returned = {
        n.id
        for stmt in fn.body
        if isinstance(stmt, ast.Return) and stmt.value is not None
        for n in ast.walk(stmt.value)
        if isinstance(n, ast.Name)
    }
    for stmt in fn.body:
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef) and stmt.name in returned:
            hit = _registers_param(stmt)
            if hit is not None:
                return hit
    return None


def _forwarded(config: ast.Call, dec: ast.expr) -> ast.Call:
    """Name and description given to ``@tool(...)`` when the decorator forwards ``**kwargs``."""
    if not isinstance(dec, ast.Call) or not any(kw.arg is None for kw in config.keywords):
        return config
    given = [kw for kw in dec.keywords if kw.arg in ("name", "description")]
    if not given:
        return config
    kept = [kw for kw in config.keywords if kw.arg not in ("name", "description")]
    return ast.Call(func=config.func, args=config.args, keywords=kept + given)


def _enclosing(node: ast.AST, parents: dict[int, ast.AST]) -> list[ast.AST]:
    """The functions around ``node``, innermost first."""
    out, current = [], parents.get(id(node))
    while current is not None:
        if isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
            out.append(current)
        current = parents.get(id(current))
    return out


_DICT_SCHEMA_KEYS = ("inputSchema", "input_schema")


def _from_dict(node: ast.Dict, scope: Scope) -> Found | None:
    """A tool written as a dict literal, as hand-written tools/list handlers return them.

    The dict needs a name, a description and an MCP input schema, and the name must be a
    known string. A helper that builds the dict from its own parameters is left out,
    because its callers are the real tools.
    """
    fields: dict[str, ast.expr] = {}
    for key, value in zip(node.keys, node.values, strict=True):
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            fields[key.value] = value
    schema = next((fields[k] for k in _DICT_SCHEMA_KEYS if k in fields), None)
    if schema is None or "name" not in fields or "description" not in fields:
        return None
    name, name_ok = resolve(fields["name"], scope)
    if not name_ok or not name:
        return None
    desc = resolve(fields["description"], scope)
    return Found(node.lineno, "python.dict", name, *desc, _schema_params(schema, scope))


def _builder(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.Dict | None:
    """A helper whose whole body returns a tool dict filled from its own parameters.

    ``def _t(name, desc, props=None): return {"name": name, "description": desc, ...}``.
    The name and the description must both be parameters, so a helper that only builds
    a parameter schema or a fixed tool is never mistaken for one.
    """
    body = fn.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]  # docstring
    if len(body) != 1 or not isinstance(body[0], ast.Return):
        return None
    out = body[0].value
    if not isinstance(out, ast.Dict) or fn.args.vararg:
        return None
    fields = {
        k.value: v for k, v in zip(out.keys, out.values, strict=True) if isinstance(k, ast.Constant)
    }
    params = {a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
    if not fields.keys() & set(_DICT_SCHEMA_KEYS):
        return None
    for key in ("name", "description"):
        if not (isinstance(fields.get(key), ast.Name) and fields[key].id in params):
            return None
    return out  # a ``**options`` parameter only ever fills the schema, as both names are named


class _Bind(ast.NodeTransformer):
    def __init__(self, bound: dict[str, ast.expr]) -> None:
        self.bound = bound

    def visit_Name(self, node: ast.Name) -> ast.expr:
        return self.bound.get(node.id, node)


def _from_builder(
    node: ast.Call, fn: ast.FunctionDef | ast.AsyncFunctionDef, out: ast.Dict, scope: Scope
) -> Found | None:
    """One call of a helper found by ``_builder``, with its arguments put in place."""
    a = fn.args
    positional = [p.arg for p in a.posonlyargs + a.args]
    if len(node.args) > len(positional) or any(isinstance(x, ast.Starred) for x in node.args):
        return None
    bound: dict[str, ast.expr] = {}
    defaults = zip(positional[len(positional) - len(a.defaults) :], a.defaults, strict=True)
    bound.update(defaults)
    bound.update((p.arg, d) for p, d in zip(a.kwonlyargs, a.kw_defaults, strict=True) if d)
    bound.update(zip(positional, node.args, strict=False))
    named = set(positional) | {p.arg for p in a.kwonlyargs}
    extra = ast.Dict(keys=[], values=[])
    for kw in node.keywords:
        if kw.arg is None:
            return None  # **options could hold the name or the description
        if kw.arg in named:
            bound[kw.arg] = kw.value
        elif a.kwarg is not None:
            extra.keys.append(ast.Constant(kw.arg))
            extra.values.append(kw.value)
        else:
            return None  # the call does not fit this helper
    if a.kwarg is not None:
        bound[a.kwarg.arg] = extra
    if any(p not in bound for p in named):
        return None
    filled = _Bind(bound).visit(copy.deepcopy(out))
    hit = _from_dict(filled, scope)
    if hit is not None:
        hit.line = node.lineno
        hit.pattern = "python.builder"
    return hit


def _from_json(node: ast.Call, scope: Scope) -> list[Found]:
    """``json.loads("...")`` of a known string that holds a list of tool definitions."""
    if _called(node.func) != "loads" or len(node.args) != 1 or node.keywords:
        return []
    if isinstance(node.func, ast.Attribute) and _called(node.func.value) != "json":
        return []
    text, ok = resolve(node.args[0], scope)
    if not ok or ("inputSchema" not in text and "input_schema" not in text):
        return []
    arg = node.args[0]
    # A literal that spans lines keeps the line of each tool, and an escaped one does not.
    spans = isinstance(arg, ast.Constant) and (arg.end_lineno or arg.lineno) > arg.lineno
    out = []
    # A str literal keeps the two escaped halves of an emoji apart until the server sends JSON.
    for f in manifest.extract(valid_utf8(text).encode("utf-8")):
        line = arg.lineno + f.line - 1 if spans else node.lineno
        out.append(Found(line, "python.json", f.name, f.description, True, f.params))
    return out


_COMPREHENSIONS = ast.ListComp | ast.GeneratorExp | ast.SetComp


def _target_names(target: ast.expr) -> set[str] | None:
    """Names bound by a loop target, which may hold nested tuples."""
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, ast.Tuple | ast.List):
        out: set[str] = set()
        for e in target.elts:
            inner = _target_names(e)
            if inner is None:
                return None
            out |= inner
        return out
    return None


def _bind_target(target: ast.expr, item: ast.expr, bound: dict[str, ast.expr]) -> None:
    """Fill ``bound`` from one table item. A part missing from a short item stays unbound."""
    if isinstance(target, ast.Name):
        bound[target.id] = item
    elif isinstance(target, ast.Tuple | ast.List) and isinstance(item, ast.Tuple | ast.List):
        for sub, value in zip(target.elts, item.elts, strict=False):
            _bind_target(sub, value, bound)


def _fill_table(
    elt: ast.Dict, target: ast.expr, iterable: ast.expr, scope: Scope, line: int
) -> list[Found]:
    """One tool dict for each item of a table known statically."""
    keys = {k.value for k in elt.keys if isinstance(k, ast.Constant)}
    if "name" not in keys or not keys & set(_DICT_SCHEMA_KEYS):
        return []
    names = _target_names(target)
    if not names:
        return []
    out = []
    for item, home in _table(iterable, scope) or ():
        bound: dict[str, ast.expr] = {}
        _bind_target(target, item, bound)
        if any(isinstance(n, ast.Name) and n.id in names - bound.keys() for n in ast.walk(elt)):
            continue  # the item is shorter than the loop target
        filled = _Bind(bound).visit(copy.deepcopy(elt))
        hit = _from_dict(filled, home)
        if hit is not None:
            hit.line = getattr(item, "lineno", line)
            hit.pattern = "python.table"
            out.append(hit)
    return out


def _from_table(node: ast.ListComp | ast.GeneratorExp | ast.SetComp, scope: Scope) -> list[Found]:
    """``[{"name": n, "description": d, "inputSchema": s} for n, d, s in TOOLS]``.

    Each item of a table known statically fills in the names of the loop, and the dict
    must still name an MCP input schema. A table that cannot be followed gives nothing.
    """
    elt = node.elt
    if not isinstance(elt, ast.Dict) or len(node.generators) != 1:
        return []
    gen = node.generators[0]
    if gen.ifs:
        return []
    return _fill_table(elt, gen.target, gen.iter, scope, node.lineno)


def _from_loop_table(node: ast.For, scope: Scope) -> list[Found]:
    """``for name, (fn, desc, props) in TOOLS.items(): out.append({"name": name, ...})``.

    The dict must name the loop name as the tool name, so a loop that only formats
    some other record never yields tools.
    """
    names = _target_names(node.target)
    if not names:
        return []
    out = []
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Dict) or sub is node.iter:
            continue
        fields = {
            k.value: v
            for k, v in zip(sub.keys, sub.values, strict=True)
            if isinstance(k, ast.Constant)
        }
        name = fields.get("name")
        if isinstance(name, ast.Name) and name.id in names:
            out.extend(_fill_table(sub, node.target, node.iter, scope, node.lineno))
    return out


def _collects(fn: ast.FunctionDef | ast.AsyncFunctionDef, scope: Scope) -> bool:
    """A decorator that appends the function, alone or in a tuple, to a module-level list."""
    positional = fn.args.posonlyargs + fn.args.args
    if len(positional) != 1:
        return False
    param = positional[0].arg
    for sub in ast.walk(fn):
        if not (
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Attribute)
            and sub.func.attr == "append"
            and isinstance(sub.func.value, ast.Name)
            and len(sub.args) == 1
        ):
            continue
        arg = sub.args[0]
        items = arg.elts if isinstance(arg, ast.Tuple) else [arg]
        if not any(isinstance(i, ast.Name) and i.id == param for i in items):
            continue
        hit = scope.lookup(sub.func.value.id)
        if hit is not None and isinstance(hit[0], ast.List):
            return True
    return False


def _collecting_factory(
    dec: ast.expr, defs: dict[str, list], scope: Scope
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    """The project's tool decorator behind ``@tool`` or ``@tool("Title")`` that collects.

    Only a decorator whose name mentions a tool counts, because route handlers and
    plugins are often collected the same way.
    """
    func = dec.func if isinstance(dec, ast.Call) else dec
    if not isinstance(func, ast.Name) or "tool" not in func.id.lower():
        return None
    local = defs.get(func.id, [])
    if len(local) == 1:
        definition, home = local[0], scope
    elif not local:
        hit = _function(func, scope)
        if hit is None:
            return None
        definition, home = hit
    else:
        return None
    if isinstance(dec, ast.Call):  # a factory returns the inner function that collects
        inner = [
            s for s in definition.body if isinstance(s, ast.FunctionDef | ast.AsyncFunctionDef)
        ]
        returned = {
            s.value.id
            for s in definition.body
            if isinstance(s, ast.Return) and isinstance(s.value, ast.Name)
        }
        inner = [s for s in inner if s.name in returned]
        return definition if len(inner) == 1 and _collects(inner[0], home) else None
    return definition if _collects(definition, home) else None


_SERVER_CLASSES = {"FastMCP", "MCPServer", "McpServer", "Server"}


def _bound_to_server(dec: ast.expr, scope: Scope) -> bool:
    """``tool = register_tools(mcp, ...)`` used as ``@tool``, where ``mcp`` is the server.

    A library builds the decorator, so its body cannot be read. The call must receive the
    server instance and the decorator name must mention a tool.
    """
    if not isinstance(dec, ast.Name) or "tool" not in dec.id.lower():
        return False
    hit = scope.lookup(dec.id)
    if hit is None or not isinstance(hit[0], ast.Call):
        return False
    call, home = hit
    for arg in call.args:
        server = home.lookup(arg.id) if isinstance(arg, ast.Name) else None
        if (
            server is not None
            and isinstance(server[0], ast.Call)
            and _called(server[0].func) in _SERVER_CLASSES
        ):
            return True
    return False


def extract(module: ast.Module, scope: Scope) -> list[Found]:
    found: list[Found] = []
    defs: dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
    decorated: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, ast.expr]] = []
    collected: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, ast.expr]] = []
    registrations: list[ast.Call] = []
    local_calls: list[ast.Call] = []
    for node in ast.walk(module):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            defs.setdefault(node.name, []).append(node)
            for dec in node.decorator_list:
                hit = _is_tool_decorator(dec)
                if hit:
                    call = hit if isinstance(hit, ast.Call) else None
                    found.append(
                        _from_function(
                            node, node.name, call, dec.lineno, "fastmcp.decorator", scope
                        )
                    )
                    break
            else:
                decorated.extend(
                    (node, d)
                    for d in node.decorator_list
                    if isinstance(d, ast.Name)
                    or (isinstance(d, ast.Call) and isinstance(d.func, ast.Name))
                )
                collected.extend((node, d) for d in node.decorator_list)
        elif isinstance(node, ast.Dict):
            hit = _from_dict(node, scope)
            if hit is not None:
                found.append(hit)
        elif isinstance(node, _COMPREHENSIONS):
            found.extend(_from_table(node, scope))
        elif isinstance(node, ast.For):
            found.extend(_from_loop_table(node, scope))
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                local_calls.append(node)
            json_tools = _from_json(node, scope)
            if json_tools:
                found.extend(json_tools)
                continue
            registration = _registration(node)
            if registration is not None:
                if isinstance(registration[1], ast.Name) or _passed_names(registration[1]):
                    registrations.append(node)
                continue
            fname = node.func.attr if isinstance(node.func, ast.Attribute) else None
            fname = fname or getattr(node.func, "id", None)
            name_node = _keyword(node, "name")
            # Tool(...), types.Tool(...) and ToolDefinition-style wrappers. Broader matching
            # pulled in catalog entries and framework internals, so the list stays explicit.
            is_tool_ctor = fname in _TOOL_CTORS or (fname or "").startswith("ToolDefinition")
            if not is_tool_ctor or name_node is None or _keyword(node, "description") is None:
                continue
            desc_node = _keyword(node, "description")
            desc = resolve(desc_node, scope) if desc_node is not None else ("", True)
            params = _schema_params(_keyword(node, "inputSchema", "input_schema"), scope)
            found.append(
                Found(node.lineno, "python.Tool", resolve(name_node, scope)[0], *desc, params)
            )

    builders: dict[str, tuple[ast.FunctionDef | ast.AsyncFunctionDef, ast.Dict] | None] = {}
    for node in local_calls:
        name = node.func.id  # type: ignore[attr-defined]
        if name not in builders:
            local = defs.get(name, [])
            out = _builder(local[0]) if len(local) == 1 else None
            builders[name] = (local[0], out) if out is not None else None
        if builders[name] is not None:
            fn, out = builders[name]  # type: ignore[misc]
            hit = _from_builder(node, fn, out, scope)
            if hit is not None:
                found.append(hit)

    own: dict[tuple[int, bool], tuple[ast.Call, ast.Call, str] | None] = {}

    def registers(
        fn: ast.FunctionDef | ast.AsyncFunctionDef, called: bool = False
    ) -> tuple[ast.Call, ast.Call, str] | None:
        if (id(fn), called) not in own:
            own[(id(fn), called)] = _own_decorator(fn, called)
        return own[(id(fn), called)]

    top = {id(stmt) for stmt in module.body}  # its bare uses may live in any file
    used: set[int] = set()  # decorators with a bare use in this file
    for node, dec in decorated:
        called = isinstance(dec, ast.Call)
        ref = dec.func if isinstance(dec, ast.Call) else dec
        assert isinstance(ref, ast.Name)
        local = defs.get(ref.id, [])
        if len(local) == 1:
            definition = local[0]
        elif not local:
            hit = _function(ref, scope)
            definition = hit[0] if hit else None
        else:
            definition = None
        registered = registers(definition, called) if definition is not None else None
        if registered is not None:
            used.add(id(definition))
            config = _forwarded(registered[1], dec)
            overrides = _overrides(config, {registered[2]: None})
            found.append(
                _from_function(
                    node, node.name, overrides, dec.lineno, "fastmcp.own_decorator", scope
                )
            )
    seen = {(f.line, f.name) for f in found}
    for node, dec in collected:
        if (dec.lineno, node.name) in seen:
            continue  # already found through a decorator that registers
        if _collecting_factory(dec, defs, scope) is not None:
            found.append(
                _from_function(node, node.name, None, dec.lineno, "python.collected", scope)
            )
        elif _bound_to_server(dec, scope):
            found.append(_from_function(node, node.name, None, dec.lineno, "python.bound", scope))
    if registrations:  # most files register with decorators, so the parent map is rarely built
        parents = {id(c): n for n in ast.walk(module) for c in ast.iter_child_nodes(n)}
        for node in registrations:
            if any(
                ((registers(fn) or (None,))[0] is node and (id(fn) in top or id(fn) in used))
                or ((registers(fn, True) or (None,))[0] is node and id(fn) in used)
                for fn in _enclosing(node, parents)
            ):
                continue  # the decorated functions are the tools, found where they are defined
            found.extend(_registered_function(node, scope, parents))
    return found
