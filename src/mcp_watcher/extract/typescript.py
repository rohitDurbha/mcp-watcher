"""Static extraction of MCP tools from TypeScript and JavaScript using tree-sitter."""

from __future__ import annotations

import re
from collections.abc import Iterator
from functools import cache
from itertools import pairwise
from typing import Any

import tree_sitter as ts
import tree_sitter_javascript as tsjs
import tree_sitter_typescript as tsts

from ..models import ParamText
from .common import (
    MAX_DEPTH,
    Resolved,
    Scope,
    concat,
    decode_escape,
    dedent,
    text,
    unresolved,
    walk,
)
from .found import Found

LANGUAGE = "typescript"
SUFFIXES = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")

_FUNCTIONS = {"arrow_function", "function_expression", "function"}
_WRAPPERS = {
    "as_expression",
    "satisfies_expression",
    "non_null_expression",
    "parenthesized_expression",
}
_SCHEMA_KEYS = ("inputSchema", "input_schema", "parameters", "paramsSchema")
_SHAPE_CALL = re.compile(r"(?:^|\.)(?:object|strictObject|looseObject|extend)$")
_CLASS_NAME_KEYS = ("name", "toolName")


@cache
def _parser(suffix: str) -> ts.Parser:
    if suffix == ".tsx":
        lang = tsts.language_tsx()
    elif suffix in (".ts", ".mts", ".cts"):
        lang = tsts.language_typescript()
    else:
        lang = tsjs.language()
    return ts.Parser(ts.Language(lang))


def parse(source: bytes, suffix: str) -> Any:
    return _parser(suffix).parse(source).root_node


def _unwrap(node: Any) -> Any:
    while node is not None and node.type in _WRAPPERS and node.named_children:
        node = node.named_children[0]
    return node


def constants(root: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for stmt in root.named_children:
        if stmt.type == "export_statement":
            stmt = stmt.child_by_field_name("declaration")
        if stmt is None or stmt.type not in ("lexical_declaration", "variable_declaration"):
            continue
        for decl in stmt.named_children:
            name, value = decl.child_by_field_name("name"), decl.child_by_field_name("value")
            if decl.type != "variable_declarator" or value is None:
                continue
            if name is not None and name.type == "identifier":
                out[text(name)] = value
    return out


def resolve(node: Any, scope: Scope, depth: int = 0) -> Resolved:
    node = _unwrap(node)
    if depth > MAX_DEPTH:
        return unresolved(text(node))
    kind = node.type
    if kind in ("string", "template_string"):
        parts: list[Resolved] = []
        for child in node.named_children:
            if child.type == "string_fragment":
                parts.append((text(child), True))
            elif child.type == "escape_sequence":
                parts.append((decode_escape(text(child)), True))
            elif child.type == "template_substitution":
                inner = child.named_children[0] if child.named_children else child
                value, ok = resolve(inner, scope, depth + 1)
                parts.append((value, True) if ok else unresolved(text(inner)))
        return concat(parts)
    if _is_plus(node):
        # A chain of plus signs is one level deep, however many literals it joins.
        return concat([resolve(part, scope, depth + 1) for part in _operands(node)])
    if kind == "identifier":
        hit = scope.lookup(text(node))
        if hit is None:
            local = _binding(node, text(node), scope)[1]
            if local is not None:
                value, ok = resolve(local, scope, depth + 1)
                if ok or _is_text(_unwrap(local)):
                    return value, ok
            return unresolved(text(node))  # a short name reads better than computed code
        return resolve(hit[0], hit[1], depth + 1)
    if kind == "member_expression":
        hit = _member(node, scope, depth)
        if hit is not None:
            return resolve(hit[0], hit[1], depth + 1)
    if kind == "call_expression":
        return _resolve_call(node, scope, depth)
    return unresolved(text(node))


def _is_plus(node: Any) -> bool:
    return node.type == "binary_expression" and text(node.child_by_field_name("operator")) == "+"


def _operands(node: Any) -> list[Any]:
    """The operands of a left-nested chain such as ``a + b + c``, in source order."""
    rights = []
    while _is_plus(node):
        rights.append(node.child_by_field_name("right"))
        node = _unwrap(node.child_by_field_name("left"))
    return [node, *reversed(rights)]


def _is_text(node: Any) -> bool:
    """A template or a ``+`` chain, which shows its literal parts even when others stay open."""
    if node.type == "binary_expression":
        return text(node.child_by_field_name("operator")) == "+"
    return node.type == "template_string"


def _namespaces(node: Any, scope: Scope) -> set[str]:
    """Names bound by ``import * as name`` in the file that holds ``node``."""
    if "namespaces" not in scope.memo:
        while node.parent is not None:
            node = node.parent
        imports = (c for c in node.named_children if c.type == "import_statement")
        scope.memo["namespaces"] = {
            text(sub.named_children[0])
            for stmt in imports
            for sub in walk(stmt)
            if sub.type == "namespace_import" and sub.named_children
        }
    return scope.memo["namespaces"]


def _lookup_object(node: Any, scope: Scope, depth: int) -> tuple[Any, Scope]:
    node = _unwrap(node)
    hit = None
    if node is not None and node.type == "identifier":
        hit = scope.lookup(text(node))
    elif node is not None and node.type == "member_expression" and depth < MAX_DEPTH:
        hit = _member(node, scope, depth + 1)
    if hit is not None:
        target = _unwrap(hit[0])
        if target.type == "object":
            return target, hit[1]
    return None, scope


def _member(node: Any, scope: Scope, depth: int = 0) -> tuple[Any, Scope] | None:
    """What ``schemas.name`` points at, for an object constant or a namespace import."""
    owner = _unwrap(node.child_by_field_name("object"))
    key = text(node.child_by_field_name("property"))
    if owner.type == "identifier" and text(owner) in _namespaces(node, scope):
        hits = scope.table.get(key, [])
        return hits[0] if len(hits) == 1 else None
    obj, home = _lookup_object(owner, scope, depth)
    value = _pair(obj, key) if obj is not None else None
    return (value, home) if value is not None else None


def _resolve_call(node: Any, scope: Scope, depth: int) -> Resolved:
    func = node.child_by_field_name("function")
    args = node.child_by_field_name("arguments")
    arg_list = [a for a in args.named_children if a.type != "comment"] if args else []
    if func.type == "member_expression":
        method = text(func.child_by_field_name("property"))
        target = _unwrap(func.child_by_field_name("object"))
        if method == "join" and target.type == "array" and len(arg_list) <= 1:
            sep = resolve(arg_list[0], scope, depth + 1) if arg_list else (",", True)
            items = [resolve(e, scope, depth + 1) for e in target.named_children]
            return sep[0].join(t for t, _ in items), sep[1] and all(ok for _, ok in items)
        if method in ("trim", "trimStart", "trimEnd") and not arg_list:
            value, ok = resolve(target, scope, depth + 1)
            return value.strip(), ok
    if func.type == "identifier" and text(func) in ("dedent", "outdent"):
        source = args if args is not None and args.type == "template_string" else None
        source = source or (arg_list[0] if arg_list else None)
        if source is not None:
            value, ok = resolve(source, scope, depth + 1)
            return dedent(value), ok
    return unresolved(text(node))


def _key(pair: Any, scope: Scope) -> str | None:
    key = pair.child_by_field_name("key")
    if key is None:
        return None
    if key.type in ("property_identifier", "identifier"):
        return text(key)
    if key.type == "string":
        return resolve(key, scope)[0]
    return None


def _pair(obj: Any, name: str, scope: Scope | None = None) -> Any:
    for child in obj.named_children:
        if child.type == "pair" and _key(child, scope or Scope({})) == name:
            return child.child_by_field_name("value")
    return None


def _describe_calls(node: Any, scope: Scope) -> list[str]:
    out = []
    for sub in walk(node):
        if sub.type != "call_expression":
            continue
        func = sub.child_by_field_name("function")
        if (
            func.type == "member_expression"
            and text(func.child_by_field_name("property")) == "describe"
        ):
            args = sub.child_by_field_name("arguments")
            if args is not None and args.named_children:
                out.append(resolve(args.named_children[0], scope)[0])
    out.reverse()  # outer .describe() wraps inner ones, so report innermost first
    return out


def _follow(node: Any, scope: Scope) -> tuple[Any, Scope] | None:
    """The schema a name stands for, unless an enclosing function binds that name."""
    node = _unwrap(node)
    if node.type in ("identifier", "shorthand_property_identifier"):
        name = text(node)
        bound, value = _binding(node, name, scope)
        if bound:
            return (value, scope) if value is not None else None
        return scope.lookup(name)
    if node.type == "member_expression":
        owner = _unwrap(node.child_by_field_name("object"))
        if _is_shape(node):  # z.object({...}).shape
            return (owner, scope) if owner.type == "call_expression" else _follow(owner, scope)
        if owner.type == "member_expression" and _is_shape(owner):  # Schema.shape.field
            whole = _follow(owner, scope)
            shape = _zod_object_shape(whole[0]) if whole is not None else None
            value = _pair(shape, text(node.child_by_field_name("property"))) if shape else None
            return (value, whole[1]) if value is not None else None
        while owner.type == "member_expression":
            owner = _unwrap(owner.child_by_field_name("object"))
        if owner.type == "identifier" and not _shadowed(owner, text(owner), scope):
            return _member(node, scope)
    return None


def _is_shape(node: Any) -> bool:
    return text(node.child_by_field_name("property")) == "shape"


Seen = set[tuple[str | None, int]]


def _shared_params(node: Any, scope: Scope, parent: str | None, seen: Seen) -> list[ParamText]:
    """Parameter text of a schema that is only named here and declared somewhere else."""
    hit = _follow(node, scope)
    if hit is None or (parent, hit[0].id) in seen:
        return []
    seen.add((parent, hit[0].id))
    return _params(hit[0], hit[1], parent, seen)


def _schema_names(node: Any) -> Iterator[Any]:
    """Names inside a schema call that may stand for another schema, in source order."""
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type in ("identifier", "shorthand_property_identifier", "member_expression"):
            yield current
            continue
        if current.type in _FUNCTIONS or current.type == "template_string":
            continue  # a refinement or a message, which the assistant never gets as a schema
        children = current.named_children
        if current.type == "call_expression":  # in Shared.optional() only Shared is a schema
            func = current.child_by_field_name("function")
            owner = func.child_by_field_name("object")
            children = [owner] if owner is not None else []
            children += [c for c in current.named_children if c != func]
        stack.extend(reversed(children))


def _value_params(node: Any, scope: Scope, parent: str | None, seen: Seen) -> list[ParamText]:
    """Every description inside one schema value, then those of the schemas it names."""
    out = [ParamText(parent, t) for t in _describe_calls(node, scope)]
    for name in _schema_names(node):
        hit = _follow(name, scope)
        # A plain object is only a schema when it is the shape of z.object(shape).
        if hit is not None and (
            _unwrap(hit[0]).type == "call_expression" or _is_shape_argument(name)
        ):
            out.extend(_shared_params(name, scope, parent, seen))
    return out


def _is_shape_argument(node: Any) -> bool:
    if node.parent is not None and node.parent.type == "spread_element":
        node = node.parent.parent  # z.object({ ...shape })
    call = node.parent.parent if node.parent is not None else None
    if call is None or node.parent.type != "arguments" or call.type != "call_expression":
        return False
    func = call.child_by_field_name("function")
    return func is not None and _SHAPE_CALL.search(text(func)[-20:]) is not None


def _params(
    node: Any, scope: Scope, parent: str | None = None, seen: Seen | None = None
) -> list[ParamText]:
    node = _unwrap(node)
    seen = set() if seen is None else seen
    if node is None:
        return []
    if node.type in ("identifier", "shorthand_property_identifier", "member_expression"):
        return _shared_params(node, scope, parent, seen)
    if node.type == "call_expression":
        shape = _zod_object_shape(node)
        if shape is not None:
            return _params(shape, scope, parent, seen)
    if node.type != "object":
        return _value_params(node, scope, parent, seen)
    out: list[ParamText] = []
    for pair in node.named_children:
        if pair.type == "shorthand_property_identifier":
            out.extend(_shared_params(pair, scope, text(pair), seen))
        elif pair.type == "spread_element" and pair.named_children:
            out.extend(_params(pair.named_children[0], scope, parent, seen))
        if pair.type != "pair":
            continue
        key = _key(pair, scope)
        value = _unwrap(pair.child_by_field_name("value"))
        if key == "description" and parent != "properties":
            out.append(ParamText(parent, resolve(value, scope)[0]))
        elif value.type in ("object", "identifier", "member_expression"):
            out.extend(_params(value, scope, key, seen))
        else:
            out.extend(_value_params(value, scope, key, seen))
    return out


def _zod_object_shape(node: Any) -> Any:
    """Return the shape object inside ``z.object({...})``, even when chained."""
    for sub in walk(node):
        if sub.type != "call_expression":
            continue
        func = sub.child_by_field_name("function")
        prop = func.child_by_field_name("property") if func.type == "member_expression" else None
        args = sub.child_by_field_name("arguments")
        if prop is not None and text(prop) == "object" and args is not None and args.named_children:
            first = _unwrap(args.named_children[0])
            if first.type == "object":
                return first
    return None


def _is_string_like(node: Any, scope: Scope) -> bool:
    node = _unwrap(node)
    if node.type in ("object", *_FUNCTIONS):
        return False
    if node.type == "identifier":
        hit = scope.lookup(text(node))
        return hit is None or _unwrap(hit[0]).type not in ("object", *_FUNCTIONS)
    return True


_CASTS = ("as_expression", "satisfies_expression", "parenthesized_expression")


def _in_tools_array(obj: Any) -> bool:
    """An object inside ``tools: [...]`` or inside ``const TOOLS: ToolDef[] = [...]``.

    The variable must be named tools in any case, so a palette such as ``EDITOR_TOOLS``
    stays unread.
    """
    parent = obj.parent
    if parent is None or parent.type != "array":
        return False
    holder = parent.parent
    while holder is not None and holder.type in _CASTS:
        holder = holder.parent
    if holder is None:
        return False
    if holder.type == "pair":
        key = holder.child_by_field_name("key")
        return key is not None and text(key).strip("\"'`") == "tools"
    if holder.type == "variable_declarator":
        name = holder.child_by_field_name("name")
        return name is not None and name.type == "identifier" and text(name).lower() == "tools"
    return False


_ARRAY_SCHEMA_KEYS = ("schema", "input")


_SCOPES = (*_FUNCTIONS, "function_declaration", "method_definition")


def _bound_names(func: Any) -> dict[str, Any]:
    """Names bound as a parameter or variable anywhere inside a function.

    The value is the constant a name stands for, or None when the name is a parameter, is
    declared twice or belongs to a function further inside.
    """
    names: dict[str, Any] = {}
    for sub in walk(func):
        if sub.type in ("variable_declarator", "required_parameter", "optional_parameter"):
            bound = sub.child_by_field_name("name") or sub.child_by_field_name("pattern")
            if bound is None:
                continue
            owner = sub.parent
            while owner.type not in _SCOPES:
                owner = owner.parent
            plain = sub.type == "variable_declarator" and owner == func
            value = sub.child_by_field_name("value") if plain else None
            names[text(bound)] = None if text(bound) in names else value
    params = func.child_by_field_name("parameters") or func.child_by_field_name("parameter")
    if params is not None:
        kinds = ("identifier", "shorthand_property_identifier_pattern")
        names |= {text(s): None for s in walk(params) if s.type in kinds}
    return names


def _binding(node: Any, name: str, scope: Scope) -> tuple[bool, Any]:
    """Whether an enclosing function binds ``name``, and the constant it stands for there."""
    parent = node.parent
    while parent is not None:
        if parent.type in _SCOPES:
            key = ("bound", parent.id)
            if key not in scope.memo:
                scope.memo[key] = _bound_names(parent)
            if name in scope.memo[key]:
                return True, scope.memo[key][name]
        parent = parent.parent
    return False, None


def _shadowed(node: Any, name: str, scope: Scope) -> bool:
    """True when an enclosing function binds ``name`` as a parameter or local variable."""
    return _binding(node, name, scope)[0]


def _from_tool_function(node: Any, args: list[Any], scope: Scope) -> Found | None:
    """``tool('name', { description, input })`` from the mcp-ts-core framework."""
    if len(args) != 2 or not _is_string_like(args[0], scope):
        return None
    config = _unwrap(args[1])
    if config.type != "object":
        return None
    desc_node = _pair(config, "description", scope)
    if desc_node is None:
        return None
    keys = ("input", *_SCHEMA_KEYS)
    schema = next((v for k in keys if (v := _pair(config, k, scope)) is not None), None)
    name, name_ok = resolve(args[0], scope)
    if not name_ok:
        return None  # LangChain's tool(fn, { description }) wraps a function, not a name
    params = _params(schema, scope) if schema is not None else []
    return Found(node.start_point[0] + 1, "ts.tool", name, *resolve(desc_node, scope), params)


def _from_call(node: Any, scope: Scope) -> Found | None:
    func = node.child_by_field_name("function")
    if func is not None and func.type == "identifier" and text(func) == "tool":
        args_node = node.child_by_field_name("arguments")
        args = [a for a in args_node.named_children if a.type != "comment"] if args_node else []
        return _from_tool_function(node, args, scope)
    if func is None or func.type != "member_expression":
        return None
    method = text(func.child_by_field_name("property"))
    if method not in ("tool", "registerTool"):
        return None
    args_node = node.child_by_field_name("arguments")
    args = [a for a in args_node.named_children if a.type != "comment"] if args_node else []
    if len(args) < 2:
        return None
    name = resolve(args[0], scope)[0]
    line = node.start_point[0] + 1
    if method == "registerTool":
        config = _unwrap(args[1])
        if config.type == "identifier" and not _shadowed(node, text(config), scope):
            # registerTool(name, config, ...) with module constants, as in the reference
            # everything server. Wrappers that pass their own parameters stay unmatched.
            config, scope = _lookup_object(config, scope, 0)
            if config is None or _pair(config, "description", scope) is None:
                return None
        if config.type != "object":
            return None
        desc_node = _pair(config, "description", scope)
        desc = resolve(desc_node, scope) if desc_node is not None else ("", True)
        params = _params(_pair(config, "inputSchema", scope), scope)
        return Found(line, "ts.registerTool", name, *desc, params)
    # server.tool always ends with a handler. A handler built by a factory call, such as
    # wrapTool('name'), counts only after a name, a description and a schema.
    last = _unwrap(args[-1]).type
    factory = last == "call_expression" and len(args) >= 4 and _is_string_like(args[1], scope)
    if last not in (*_FUNCTIONS, "identifier", "member_expression") and not factory:
        return None
    rest = args[1:]
    desc: Resolved = ("", True)
    if rest and _is_string_like(rest[0], scope) and len(rest) > 1:
        desc = resolve(rest[0], scope)
        rest = rest[1:]
    schema = rest[0] if len(rest) > 1 else None
    params = _params(schema, scope) if schema is not None else []
    return Found(line, "ts.server.tool", name, *desc, params)


def _param_names(helper: Any) -> list[str | None]:
    params = helper.child_by_field_name("parameters")
    if params is None:
        single = helper.child_by_field_name("parameter")  # x => ({ ... })
        return [text(single)] if single is not None and single.type == "identifier" else []
    names: list[str | None] = []
    for param in params.named_children:
        if param.type == "comment":
            continue
        bound = param
        if param.type in ("required_parameter", "optional_parameter"):
            bound = param.child_by_field_name("pattern")
        elif param.type == "assignment_pattern":
            bound = param.child_by_field_name("left")
        names.append(text(bound) if bound is not None and bound.type == "identifier" else None)
    return names


def _returned_object(helper: Any) -> Any:
    """The object a helper returns, when returning it is all the helper does."""
    body = _unwrap(helper.child_by_field_name("body"))
    if body is None:
        return None
    if body.type == "statement_block":
        stmts = [s for s in body.named_children if s.type != "comment"]
        if len(stmts) != 1 or stmts[0].type != "return_statement" or not stmts[0].named_children:
            return None
        body = _unwrap(stmts[0].named_children[0])
    return body if body.type == "object" else None


def _field(obj: Any, name: str) -> Any:
    """A property written as ``name: value`` or as the shorthand ``name``."""
    for child in obj.named_children:
        if child.type == "shorthand_property_identifier" and text(child) == name:
            return child
    return _pair(obj, name)


def _builder_props(node: Any, bound: dict[str, Any], scope: Scope) -> list[ParamText]:
    """Parameter text of the properties of a built schema, with the arguments put in place."""
    node = _unwrap(node)
    if node.type in ("identifier", "shorthand_property_identifier"):
        if text(node) in bound:
            arg = bound[text(node)]
            return _params(arg, scope, "properties") if arg is not None else []
        return _params(node, scope, "properties")
    if node.type != "object":
        return []
    out: list[ParamText] = []
    for child in node.named_children:
        if child.type == "spread_element" and child.named_children:
            out.extend(_builder_props(child.named_children[0], bound, scope))
        elif child.type == "shorthand_property_identifier":
            out.extend(_shared_params(child, scope, text(child), set()))
        elif child.type == "pair":
            key = _key(child, scope)
            out.extend(_params(child.child_by_field_name("value"), scope, key))
    return out


def _block_functions(block: Any) -> dict[str, Any]:
    """Functions declared directly in one block, by name, as ``_local_function`` finds them."""
    out: dict[str, Any] = {}
    for stmt in block.named_children:
        if stmt.type == "export_statement":
            stmt = stmt.child_by_field_name("declaration")
        if stmt is None:
            continue
        if stmt.type == "function_declaration":
            found = stmt.child_by_field_name("name")
            if found is not None:
                out.setdefault(text(found), stmt)
        elif stmt.type in ("lexical_declaration", "variable_declaration"):
            for decl in stmt.named_children:
                bound = decl.child_by_field_name("name")
                value = _unwrap(decl.child_by_field_name("value"))
                if bound is not None and value is not None:
                    out.setdefault(text(bound), value if value.type in _FUNCTIONS else None)
    return out


def _indexed_function(node: Any, name: str, scope: Scope) -> Any:
    """``_local_function`` with each block read once, since every call in a file asks."""
    parent = node.parent
    while parent is not None:
        if parent.type in ("program", "statement_block"):
            key = ("functions", parent.id)
            if key not in scope.memo:
                scope.memo[key] = _block_functions(parent)
            if name in scope.memo[key]:
                return scope.memo[key][name]
        parent = parent.parent
    return None


def _from_builder(node: Any, scope: Scope) -> Found | None:
    """``tool('name', 'Title', 'Description', { ...props })`` through a local helper.

    The helper must do nothing but return an object with an MCP input schema, whose name
    and description are both its own parameters. A helper that fixes the name itself, or
    builds only a parameter schema, is never read as a tool builder.
    """
    func = node.child_by_field_name("function")
    args_node = node.child_by_field_name("arguments")
    if func is None or func.type != "identifier" or args_node is None:
        return None
    helper = _indexed_function(node, text(func), scope)
    if helper is None:
        return None
    memo_key = ("builder", helper.id)
    if memo_key not in scope.memo:
        scope.memo[memo_key] = None
        out = _returned_object(helper)
        names = _param_names(helper)
        if out is not None:
            fields = {k: _field(out, k) for k in ("name", "description", *_SCHEMA_KEYS)}
            name_f, desc_f = fields["name"], fields["description"]
            schema = next((fields[k] for k in _SCHEMA_KEYS if fields[k] is not None), None)
            if (
                schema is not None
                and name_f is not None
                and desc_f is not None
                and _unwrap(name_f).type in ("identifier", "shorthand_property_identifier")
                and _unwrap(desc_f).type in ("identifier", "shorthand_property_identifier")
                and text(_unwrap(name_f)) in names
                and text(_unwrap(desc_f)) in names
            ):
                scope.memo[memo_key] = (names, text(_unwrap(name_f)), text(_unwrap(desc_f)), schema)
    spec = scope.memo[memo_key]
    if spec is None:
        return None
    names, name_param, desc_param, schema = spec
    args = [a for a in args_node.named_children if a.type != "comment"]
    if any(a.type == "spread_element" for a in args):
        return None
    bound = {n: (args[i] if i < len(args) else None) for i, n in enumerate(names) if n}
    if bound[name_param] is None or bound[desc_param] is None:
        return None
    name, name_ok = resolve(bound[name_param], scope)
    if not name_ok or not name:
        return None
    props = _field(schema, "properties") if _unwrap(schema).type == "object" else None
    params = _builder_props(props, bound, scope) if props is not None else []
    desc = resolve(bound[desc_param], scope)
    return Found(node.start_point[0] + 1, "ts.builder", name, *desc, params)


_REGISTERS = ("registerTool", "addTool", "tool")


def _local_function(node: Any, name: str) -> Any:
    """A function declared under ``name`` in a block around ``node``, or None."""
    parent = node.parent
    while parent is not None:
        if parent.type in ("program", "statement_block"):
            for stmt in parent.named_children:
                if stmt.type == "export_statement":
                    stmt = stmt.child_by_field_name("declaration")
                if stmt is None:
                    continue
                if stmt.type == "function_declaration":
                    found = stmt.child_by_field_name("name")
                    if found is not None and text(found) == name:
                        return stmt
                elif stmt.type in ("lexical_declaration", "variable_declaration"):
                    for decl in stmt.named_children:
                        bound = decl.child_by_field_name("name")
                        value = _unwrap(decl.child_by_field_name("value"))
                        if bound is not None and text(bound) == name and value is not None:
                            return value if value.type in _FUNCTIONS else None
        parent = parent.parent
    return None


def _forwards_name(node: Any, func: Any, index: int) -> bool:
    """Whether a local helper passes its parameter at ``index`` first to ``registerTool``."""
    if func.type != "identifier":
        return False
    helper = _local_function(node, text(func))
    params = helper.child_by_field_name("parameters") if helper is not None else None
    if params is None:
        return False
    names = []
    for param in params.named_children:
        bound = param.child_by_field_name("pattern") if param.type != "identifier" else param
        names.append(text(bound) if bound is not None and bound.type == "identifier" else None)
    if index >= len(names) or names[index] is None:
        return False
    for sub in walk(helper):
        if sub.type != "call_expression":
            continue
        callee = sub.child_by_field_name("function")
        if callee is None:
            continue
        if callee.type == "member_expression":
            callee = callee.child_by_field_name("property")
        call_args = sub.child_by_field_name("arguments")
        first = call_args.named_children[0] if call_args and call_args.named_children else None
        if (
            callee is not None
            and text(callee) in _REGISTERS
            and first is not None
            and first.type == "identifier"
            and text(first) == names[index]
        ):
            return True
    return False


_TOOL_HELPER = re.compile(r"(?:^tool|Tool)$")


def _tool_helper(func: Any) -> bool:
    """``tool``, a name ending in ``Tool`` such as ``defineTool``, or Effect's ``Tool.make``."""
    if func.type == "member_expression":
        prop = func.child_by_field_name("property")
        obj = func.child_by_field_name("object")
        if prop is not None and obj is not None and text(prop) == "make":
            return text(obj).split(".")[-1] == "Tool"
        func = prop
    return func is not None and bool(_TOOL_HELPER.search(text(func)))


def _from_named_config(node: Any, scope: Scope) -> Found | None:
    """``defineTool(server, 'name', { description, inputSchema })`` and ``Tool.make``.

    Project helpers that forward to ``registerTool`` and Effect's ``Tool.make`` pass the
    name as a string just before a config object. The object must hold a description and
    no name of its own, and the name must be a known string. The called function must be
    named as a tool helper or be a local helper that hands that argument straight to
    ``registerTool``, because other helpers often take a key that only maps to the name.
    """
    func = node.child_by_field_name("function")
    args_node = node.child_by_field_name("arguments")
    if func is None or args_node is None:
        return None
    args = [a for a in args_node.named_children if a.type != "comment"]
    for index, (before, arg) in enumerate(pairwise(args)):
        config = _unwrap(arg)
        if config.type != "object" or _pair(config, "name", scope) is not None:
            continue
        desc_node = _pair(config, "description", scope)
        if desc_node is None or not _is_string_like(before, scope):
            continue
        if not _tool_helper(func) and not _forwards_name(node, func, index):
            continue  # a helper such as register('create', ...) may map a key to the name
        name, name_ok = resolve(before, scope)
        if not name_ok or not name:
            continue
        schema = next((v for k in _SCHEMA_KEYS if (v := _pair(config, k, scope)) is not None), None)
        params = _params(schema, scope) if schema is not None else []
        line = config.start_point[0] + 1
        return Found(line, "ts.named_config", name, *resolve(desc_node, scope), params)
    return None


_HANDLER_KEYS = ("handler", "execute")


def _has_handler(obj: Any) -> bool:
    """A ``handler`` or ``execute`` property, written as a pair, a shorthand or a method."""
    for child in obj.named_children:
        if child.type == "pair":
            key = child.child_by_field_name("key")
        elif child.type == "method_definition":
            key = child.child_by_field_name("name")
        else:
            key = child if child.type == "shorthand_property_identifier" else None
        if key is not None and text(key) in _HANDLER_KEYS:
            return True
    return False


def _handler_schema(obj: Any, scope: Scope) -> Any:
    """``{ name, description, schema, handler }``, where a zod schema sits beside its handler.

    A bare ``schema`` key is common in data and form definitions, so it counts only next
    to a handler that runs the tool.
    """
    if not _has_handler(obj):
        return None
    found = _pair(obj, "schema", scope)
    if found is not None:
        return found
    return next(
        (
            c
            for c in obj.named_children
            if c.type == "shorthand_property_identifier" and text(c) == "schema"
        ),
        None,
    )


def _from_route(node: Any, scope: Scope) -> Found | None:
    """A route that names the tool it becomes, ``{ toolName, toolDescription, inputSchema }``.

    Its own ``description`` usually describes the HTTP route, so the tool text wins.
    """
    name_node = _pair(node, "toolName", scope)
    desc_node = _pair(node, "toolDescription", scope)
    if name_node is None or desc_node is None:
        return None
    schema = next((v for k in _SCHEMA_KEYS if (v := _pair(node, k, scope)) is not None), None)
    if schema is None:
        return None
    name, name_ok = resolve(name_node, scope)
    if not name_ok or not name:
        return None
    desc = resolve(desc_node, scope)
    return Found(node.start_point[0] + 1, "ts.object", name, *desc, _params(schema, scope))


def _from_object(node: Any, scope: Scope) -> Found | None:
    route = _from_route(node, scope)
    if route is not None:
        return route
    desc_node = _pair(node, "description", scope)
    if desc_node is None:
        return None
    schema = next((v for k in _SCHEMA_KEYS if (v := _pair(node, k, scope)) is not None), None)
    name_node = _pair(node, "name", scope)
    if schema is None and name_node is not None:
        schema = _handler_schema(node, scope)
    if name_node is None:
        # A map of tools keyed by name, e.g. { list_tables: { description, parameters } }
        parent = node.parent
        if schema is None or parent is None or parent.type != "pair":
            return None
        name = _key(parent, scope)
        if not name or name in ("properties", *_SCHEMA_KEYS):
            return None
    else:
        if schema is None:
            if not _in_tools_array(node):
                return None
            # Inside a tools array a zod schema may sit under a shorter key.
            schema = next(
                (v for k in _ARRAY_SCHEMA_KEYS if (v := _pair(node, k, scope)) is not None), None
            )
        name, name_ok = resolve(name_node, scope)
        if not name_ok and _unwrap(name_node).type != "identifier":
            return None
    desc = resolve(desc_node, scope)
    params = _params(schema, scope) if schema is not None else []
    return Found(node.start_point[0] + 1, "ts.object", name, *desc, params)


def _from_class(node: Any, scope: Scope) -> Found | None:
    """Class-based tools such as ``class FindTool extends ToolBase { static toolName = ... }``."""
    class_name = node.child_by_field_name("name")
    body = node.child_by_field_name("body")
    if class_name is None or body is None or not text(class_name).endswith("Tool"):
        return None
    fields: dict[str, Any] = {}
    for member in body.named_children:
        if member.type not in ("public_field_definition", "field_definition"):
            continue
        key = member.child_by_field_name("name") or member.child_by_field_name("property")
        value = member.child_by_field_name("value")
        if key is not None and value is not None:
            fields[text(key)] = value
    name_node = next((fields[k] for k in _CLASS_NAME_KEYS if k in fields), None)
    if name_node is None or "description" not in fields:
        return None
    name = resolve(name_node, scope)[0]
    desc = resolve(fields["description"], scope)
    return Found(node.start_point[0] + 1, "ts.class", name, *desc, [])


def extract(root: Any, scope: Scope) -> list[Found]:
    found = []
    for node in walk(root):
        hit = None
        if node.type == "call_expression":
            hit = (
                _from_call(node, scope)
                or _from_named_config(node, scope)
                or _from_builder(node, scope)
            )
        elif node.type == "object":
            hit = _from_object(node, scope)
        elif node.type in ("class_declaration", "class"):
            hit = _from_class(node, scope)
        if hit is not None:
            found.append(hit)
    scope.memo.clear()  # it points into this syntax tree, which would otherwise stay in memory
    return found
