"""Static extraction of MCP tools from Rust using tree-sitter.

Covers the official rmcp SDK (``#[tool(description = ...)]`` methods, with parameter text
from the fields of their ``Parameters<T>`` struct), tool objects written inside
``serde_json::json!``, and ``Tool { name, description, .. }`` struct literals, along
with records such as ``ToolDefinition`` that also carry an input schema.
Macros are never expanded. Their token trees are read as plain tokens.
"""

from __future__ import annotations

import re
from functools import cache
from typing import Any

import tree_sitter as ts
import tree_sitter_rust as tsrust

from ..models import ParamText
from .common import MAX_DEPTH, Resolved, Scope, concat, text, unresolved
from .found import Found

LANGUAGE = "rust"
SUFFIXES = (".rs",)
_STRUCT = "struct "  # prefix for struct names in the scope, so they never clash with constants
_SCHEMA_KEYS = ("inputSchema", "input_schema")
_ROUTERS = {"tool_router", "tool_box"}
_STRING_METHODS = {"to_string", "to_owned", "into", "as_str"}
_STRING_WRAPPERS = {"from", "Borrowed", "Owned", "new"}  # String::from("..") and friends
# Every pattern below needs one of these in the file, so other files skip the walk.
_MARKERS = (b"tool", b"Tool", b"inputSchema", b"input_schema")
_OPTION_WRAPPERS = {"Some", "Cow::Borrowed", "Cow::Owned"}
_SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", "'": "'", '"': '"'}
_FORMAT_FIELD = re.compile(r"\{\{|\}\}|\{([^{}]*)\}")


@cache
def _parser() -> ts.Parser:
    return ts.Parser(ts.Language(tsrust.language()))


def parse(source: bytes) -> Any:
    return _parser().parse(source).root_node


def _is_test_module(node: Any) -> bool:
    name = node.child_by_field_name("name")
    if name is not None and text(name) == "tests":
        return True
    return any(_attr_name(a) == "cfg" and "test" in text(a) for a in _attributes(node))


def _items(root: Any) -> list[Any]:
    """Top-level items, including those inside modules that are not test modules."""
    out = []
    stack = [root]
    while stack:
        node = stack.pop()
        for child in node.named_children:
            if child.type == "mod_item":
                body = child.child_by_field_name("body")
                if body is not None and not _is_test_module(child):
                    stack.append(body)
            else:
                out.append(child)
    return out


def constants(root: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in _items(root):
        if item.type in ("const_item", "static_item"):
            name = item.child_by_field_name("name")
            value = item.child_by_field_name("value")
            if name is not None and value is not None:
                out[text(name)] = value
        elif item.type == "struct_item":
            name = item.child_by_field_name("name")
            if name is not None:
                out[_STRUCT + text(name)] = item
    return out


# ---------------------------------------------------------------------------- strings


def _string(node: Any) -> str:
    """Decode a Rust string literal, including line continuations."""
    if node.type == "raw_string_literal":
        return "".join(text(c) for c in node.named_children if c.type == "string_content")
    parts: list[str] = []
    skip_space = False
    for child in node.named_children:
        if child.type == "escape_sequence":
            seq = text(child)
            body = seq[1:]
            if body[:1] in ("\n", "\r"):
                skip_space = True  # a backslash at the end of a line drops the indentation
                continue
            if body in _SIMPLE_ESCAPES:
                parts.append(_SIMPLE_ESCAPES[body])
            elif body[:1] in ("x", "u"):
                try:
                    parts.append(chr(int(body[1:].strip("{}"), 16)))
                except ValueError:
                    parts.append(seq)
            else:
                parts.append(seq)
        elif child.type == "string_content":
            piece = text(child)
            parts.append(piece.lstrip() if skip_space else piece)
        skip_space = False
    return "".join(parts)


def _let_value(node: Any, name: str) -> Any | None:
    """The value of the last ``let name = ...`` before ``node`` in an enclosing block."""
    current = node
    while current is not None:
        parent = current.parent
        if parent is not None and parent.type == "block":
            hit = None
            for stmt in parent.named_children:
                if stmt.start_byte >= node.start_byte:
                    break
                if stmt.type != "let_declaration":
                    continue
                pattern = stmt.child_by_field_name("pattern")
                value = stmt.child_by_field_name("value")
                if pattern is not None and value is not None and text(pattern) == name:
                    hit = value
            if hit is not None:
                return hit
        if parent is not None and parent.type == "function_item":
            return None
        current = parent
    return None


def _identifier(node: Any, name: str, scope: Scope, depth: int) -> Resolved:
    local = _let_value(node, name)
    if local is not None:
        return resolve(local, scope, depth + 1)
    hit = scope.lookup(name)
    if hit is None:
        return unresolved(name)
    return resolve(hit[0], hit[1], depth + 1)


def _format(args: list[list[Any]], scope: Scope, depth: int) -> Resolved:
    """``format!`` with a literal template, inline names and plain positional arguments."""
    if (
        not args
        or len(args[0]) != 1
        or args[0][0].type not in ("string_literal", "raw_string_literal")
    ):
        return unresolved(" ".join(text(t) for group in args for t in group))
    template = _string(args[0][0])
    positional = [g for g in args[1:] if not (len(g) > 2 and text(g[1]) == "=")]
    named = {text(g[0]): g[2:] for g in args[1:] if len(g) > 2 and text(g[1]) == "="}
    parts: list[Resolved] = []
    pos = 0
    last = 0
    for match in _FORMAT_FIELD.finditer(template):
        parts.append((template[last : match.start()], True))
        last = match.end()
        token = match.group(0)
        if token in ("{{", "}}"):
            parts.append((token[0], True))
            continue
        field = match.group(1)
        if field == "":
            group = positional[pos] if pos < len(positional) else None
            pos += 1
            parts.append(_tokens(group, scope, depth + 1) if group else unresolved("{}"))
        elif field.isidentifier():
            group = named.get(field)
            if group is not None:
                parts.append(_tokens(group, scope, depth + 1))
            else:
                parts.append(_identifier(args[0][0], field, scope, depth))
        else:
            parts.append(unresolved(token))
    parts.append((template[last:], True))
    return concat(parts)


def _split(tree: Any, sep: str = ",") -> list[list[Any]]:
    """The tokens of a token tree, split on a top-level separator."""
    groups: list[list[Any]] = [[]]
    for child in tree.children[1:-1]:
        if child.type == sep:
            groups.append([])
        elif child.type not in ("line_comment", "block_comment"):
            groups[-1].append(child)
    return [g for g in groups if g]


def _macro(name: str, tree: Any, scope: Scope, depth: int) -> Resolved:
    args = _split(tree)
    if name in ("format", "formatdoc"):
        return _format(args, scope, depth)
    if name == "concat":
        return concat([_tokens(group, scope, depth + 1) for group in args])
    if name == "indoc" and len(args) == 1:
        return _tokens(args[0], scope, depth + 1)
    return unresolved(f"{name}!{text(tree)}")


def _tokens(tokens: list[Any], scope: Scope, depth: int = 0) -> Resolved:
    """Resolve a value written as tokens inside a macro, such as one field of ``json!``."""
    if depth > MAX_DEPTH or not tokens:
        return unresolved(" ".join(text(t) for t in tokens))
    first = tokens[0]
    if len(tokens) == 1:
        return resolve(first, scope, depth)
    if first.type == "identifier" and text(tokens[1]) == "!" and len(tokens) == 3:
        return _macro(text(first), tokens[2], scope, depth)
    if (
        len(tokens) == 2
        and text(first) in _OPTION_WRAPPERS
        and tokens[1].type == "token_tree"
        and len(_split(tokens[1])) == 1
    ):
        return _tokens(_split(tokens[1])[0], scope, depth + 1)  # Some("text")
    if first.type in ("string_literal", "raw_string_literal", "identifier"):
        rest = tokens[1:]
        # "text".to_string(), NAME.into() and similar calls keep the text as it is.
        if (
            len(rest) in (2, 3)
            and text(rest[0]) == "."
            and text(rest[1]) in _STRING_METHODS
            and (len(rest) == 2 or rest[2].type == "token_tree")
        ):
            return resolve(first, scope, depth)
    return unresolved(" ".join(text(t) for t in tokens))


def resolve(node: Any, scope: Scope, depth: int = 0) -> Resolved:
    if depth > MAX_DEPTH:
        return unresolved(text(node))
    kind = node.type
    if kind in ("string_literal", "raw_string_literal"):
        return _string(node), True
    if kind == "identifier":
        return _identifier(node, text(node), scope, depth)
    if kind == "reference_expression":
        value = node.child_by_field_name("value")
        return resolve(value, scope, depth + 1) if value is not None else unresolved(text(node))
    if kind == "parenthesized_expression" and node.named_children:
        return resolve(node.named_children[0], scope, depth + 1)
    if kind == "macro_invocation":
        name = node.child_by_field_name("macro")
        tree = next((c for c in node.named_children if c.type == "token_tree"), None)
        if name is not None and tree is not None:
            return _macro(text(name).split("::")[-1], tree, scope, depth)
    if kind == "call_expression":
        func = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        named = [a for a in args.named_children if a.type != "comment"] if args else []
        if func is not None and func.type == "field_expression" and not named:
            field = func.child_by_field_name("field")
            if field is not None and text(field) in _STRING_METHODS:
                return resolve(func.child_by_field_name("value"), scope, depth + 1)
        if func is not None and text(func) in _OPTION_WRAPPERS and len(named) == 1:
            return resolve(named[0], scope, depth + 1)
        if func is not None and func.type == "scoped_identifier" and len(named) == 1:
            last = func.child_by_field_name("name")
            if last is not None and text(last) in _STRING_WRAPPERS:
                return resolve(named[0], scope, depth + 1)
    return unresolved(text(node))


# ------------------------------------------------------------------------- attributes


def _attributes(node: Any) -> list[Any]:
    """The ``#[...]`` attributes written directly before an item, nearest last."""
    out = []
    prev = node.prev_sibling
    while prev is not None and prev.type in ("attribute_item", "line_comment", "block_comment"):
        if prev.type == "attribute_item":
            attr = next((c for c in prev.named_children if c.type == "attribute"), None)
            if attr is not None:
                out.append(attr)
        prev = prev.prev_sibling
    return list(reversed(out))


def _attr_name(attr: Any) -> str:
    path = attr.named_children[0] if attr.named_children else None
    return text(path).split("::")[-1] if path is not None else ""


def _attr_args(attr: Any) -> dict[str, list[Any]]:
    """``key = value`` pairs of an attribute such as ``#[tool(name = "x", description = ..)]``."""
    tree = next((c for c in attr.named_children if c.type == "token_tree"), None)
    if tree is None:
        return {}
    out = {}
    for group in _split(tree):
        if len(group) >= 3 and group[0].type == "identifier" and text(group[1]) == "=":
            out[text(group[0])] = group[2:]
        elif len(group) == 1 and group[0].type == "identifier":
            out[text(group[0])] = []
    return out


def _docs(node: Any, scope: Scope) -> Resolved | None:
    """Doc comments and ``#[doc = ..]`` attributes before an item, joined line by line."""
    lines: list[Resolved] = []
    prev = node.prev_sibling
    while prev is not None and prev.type in ("attribute_item", "line_comment", "block_comment"):
        if prev.type == "line_comment":
            doc = next((c for c in prev.named_children if c.type == "doc_comment"), None)
            if doc is not None and any(
                c.type == "outer_doc_comment_marker" for c in prev.named_children
            ):
                lines.append((text(doc).strip(), True))
        elif prev.type == "attribute_item":
            attr = next((c for c in prev.named_children if c.type == "attribute"), None)
            if attr is not None and _attr_name(attr) == "doc":
                value = attr.child_by_field_name("value")
                if value is not None:
                    lines.append(resolve(value, scope))
        prev = prev.prev_sibling
    if not lines:
        return None
    lines.reverse()
    joined = "\n".join(line[0] for line in lines).strip()
    return joined, all(line[1] for line in lines)


def _described(node: Any, scope: Scope) -> Resolved | None:
    """Text for a field or parameter, from ``#[schemars(description)]`` or doc comments."""
    for attr in _attributes(node):
        if _attr_name(attr) in ("schemars", "schema", "param"):
            value = _attr_args(attr).get("description")
            if value:
                return _tokens(value, scope)
    return _docs(node, scope)


# ------------------------------------------------------------------------ parameters


def _struct_params(type_node: Any, scope: Scope, seen: set[str]) -> list[ParamText]:
    name = text(type_node).split("::")[-1].split("<")[0]
    if name in seen:
        return []
    hit = scope.lookup(_STRUCT + name)
    if hit is None:
        return []
    struct, struct_scope = hit
    body = struct.child_by_field_name("body")
    if body is None or body.type != "field_declaration_list":
        return []
    out = []
    for field in body.named_children:
        if field.type != "field_declaration":
            continue
        field_name = field.child_by_field_name("name")
        desc = _described(field, struct_scope)
        if field_name is not None and desc is not None and desc[0]:
            out.append(ParamText(text(field_name), desc[0]))
    return out


def _inner_type(type_node: Any) -> Any | None:
    """``T`` from ``Parameters<T>`` or ``Json<T>``."""
    if type_node is None or type_node.type != "generic_type":
        return None
    outer = type_node.child_by_field_name("type")
    if outer is None or text(outer).split("::")[-1] not in ("Parameters", "Json"):
        return None
    args = type_node.child_by_field_name("type_arguments")
    named = [a for a in args.named_children] if args is not None else []
    return named[0] if len(named) == 1 else None


def _function_params(fn: Any, scope: Scope) -> list[ParamText]:
    params = fn.child_by_field_name("parameters")
    if params is None:
        return []
    out: list[ParamText] = []
    for param in params.named_children:
        if param.type != "parameter":
            continue
        type_node = param.child_by_field_name("type")
        inner = _inner_type(type_node)
        attrs = {_attr_name(a): _attr_args(a) for a in _attributes(param)}
        if inner is not None or "aggr" in attrs.get("tool", {}):
            out.extend(_struct_params(inner or type_node, scope, set()))
            continue
        if "tool" in attrs or "schemars" in attrs:
            pattern = param.child_by_field_name("pattern")
            desc = _described(param, scope)
            if pattern is not None and desc is not None and desc[0]:
                out.append(ParamText(text(pattern), desc[0]))
    return out


# ---------------------------------------------------------------------------- tools


def _in_router(fn: Any) -> bool:
    body = fn.parent
    impl = body.parent if body is not None else None
    if impl is None or impl.type != "impl_item":
        return False
    return any(_attr_name(a) in _ROUTERS for a in _attributes(impl))


def _from_function(fn: Any, scope: Scope) -> Found | None:
    tool = next((a for a in _attributes(fn) if _attr_name(a) == "tool"), None)
    if tool is None:
        return None
    args = _attr_args(tool)
    if "description" not in args and not _in_router(fn):
        return None  # another crate's #[tool] attribute, outside any rmcp router
    fn_name = fn.child_by_field_name("name")
    if fn_name is None:
        return None
    name = _tokens(args["name"], scope)[0] if args.get("name") else text(fn_name)
    if args.get("description"):
        desc = _tokens(args["description"], scope)
    else:
        desc = _docs(fn, scope) or ("", True)
    line = tool.start_point[0] + 1
    return Found(line, "rust.rmcp.tool", name, *desc, _function_params(fn, scope))


def _pairs(tree: Any) -> dict[str, list[Any]] | None:
    """``"key": value`` pairs of one ``{ .. }`` object inside ``json!``."""
    if not tree.children or tree.children[0].type != "{":
        return None
    out: dict[str, list[Any]] = {}
    for group in _split(tree):
        if len(group) >= 3 and group[0].type == "string_literal" and text(group[1]) == ":":
            out[_string(group[0])] = group[2:]
    return out


def _json_params(
    tokens: list[Any], scope: Scope, parent: str | None, depth: int
) -> list[ParamText]:
    if depth > MAX_DEPTH or len(tokens) != 1 or tokens[0].type != "token_tree":
        return []
    pairs = _pairs(tokens[0])
    if pairs is None:
        return []
    out = []
    for key, value in pairs.items():
        if key == "description" and parent not in (None, "properties"):
            out.append(ParamText(parent, _tokens(value, scope)[0]))
        else:
            out.extend(_json_params(value, scope, key, depth + 1))
    return out


def _in_json(node: Any) -> bool:
    current = node.parent
    while current is not None and current.type == "token_tree":
        current = current.parent
    if current is None or current.type != "macro_invocation":
        return False
    name = current.child_by_field_name("macro")
    return name is not None and text(name).split("::")[-1] == "json"


def _listed_under_other_key(tree: Any) -> bool:
    """An object in a list under a key other than ``tools``, such as an event catalog."""
    array = tree.parent
    if array is None or array.type != "token_tree" or array.children[0].type != "[":
        return False
    colon = array.prev_sibling
    key = colon.prev_sibling if colon is not None and colon.type == ":" else None
    return key is not None and key.type == "string_literal" and _string(key) != "tools"


def _from_json(tree: Any, scope: Scope) -> Found | None:
    pairs = _pairs(tree)
    if pairs is None or "name" not in pairs or "description" not in pairs:
        return None
    schema = next((pairs[k] for k in _SCHEMA_KEYS if k in pairs), None)
    if schema is None or not _in_json(tree) or _listed_under_other_key(tree):
        return None
    name, name_ok = _tokens(pairs["name"], scope)
    if not name_ok or not name:
        return None
    desc = _tokens(pairs["description"], scope)
    params = _json_params(schema, scope, None, 0)
    return Found(tree.start_point[0] + 1, "rust.json", name, *desc, params)


def _is_tool_record(type_name: str, fields: Any) -> bool:
    """``FooTool { .. }``, or a record such as ``ToolDefinition`` that carries a schema."""
    if type_name.endswith("Tool"):
        return True
    return "Tool" in type_name and any(k in fields for k in _SCHEMA_KEYS)


def _schema_object(nodes: list[Any]) -> Any | None:
    """The ``{ .. }`` token tree of ``json!({ .. })`` written as a field value."""
    stack = list(reversed(nodes))
    while stack:
        node = stack.pop()
        if node.type == "token_tree" and node.children and node.children[0].type == "{":
            return node
        if node.type in ("macro_invocation", "token_tree"):
            stack.extend(reversed(node.named_children))
    return None


def _record_params(fields: dict[str, Any], scope: Scope, tokens: bool) -> list[ParamText]:
    value = next((fields[k] for k in _SCHEMA_KEYS if k in fields), None)
    if value is None:
        return []
    tree = _schema_object(value if tokens else [value])
    return _json_params([tree], scope, None, 0) if tree is not None else []


def _from_struct(node: Any, scope: Scope) -> Found | None:
    type_node = node.child_by_field_name("name")
    if type_node is None:
        return None
    body = node.child_by_field_name("body")
    fields: dict[str, Any] = {}
    for field in body.named_children if body is not None else []:
        if field.type == "field_initializer":
            key = field.child_by_field_name("field")
            value = field.child_by_field_name("value")
            if key is not None and value is not None:
                fields[text(key)] = value
    if not _is_tool_record(text(type_node).split("::")[-1], fields):
        return None
    if "name" not in fields or "description" not in fields:
        return None
    name, name_ok = resolve(fields["name"], scope)
    if not name_ok or not name:
        return None
    desc = resolve(fields["description"], scope)
    params = _record_params(fields, scope, tokens=False)
    return Found(node.start_point[0] + 1, "rust.Tool", name, *desc, params)


def _from_struct_tokens(tree: Any, scope: Scope) -> Found | None:
    """``Tool { name: .., description: .. }`` written inside a macro such as ``vec!``."""
    prev = tree.prev_sibling
    if prev is None or prev.type != "identifier" or "Tool" not in text(prev):
        return None
    if not tree.children or tree.children[0].type != "{":
        return None
    fields = {
        text(g[0]): g[2:]
        for g in _split(tree)
        if len(g) >= 3 and g[0].type == "identifier" and text(g[1]) == ":"
    }
    if not _is_tool_record(text(prev), fields):
        return None
    if "name" not in fields or "description" not in fields:
        return None
    name, name_ok = _tokens(fields["name"], scope)
    if not name_ok or not name:
        return None
    desc = _tokens(fields["description"], scope)
    params = _record_params(fields, scope, tokens=True)
    return Found(prev.start_point[0] + 1, "rust.Tool", name, *desc, params)


def wanted(source: bytes) -> bool:
    """Whether a file can hold a tool, so others skip the second parse and the walk."""
    return any(marker in source for marker in _MARKERS)


def extract(root: Any, scope: Scope) -> list[Found]:
    found = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "mod_item" and _is_test_module(node):
            continue
        hit = None
        if node.type == "function_item":
            hit = _from_function(node, scope)
        elif node.type == "token_tree":
            hit = _from_json(node, scope) or _from_struct_tokens(node, scope)
        elif node.type == "struct_expression":
            hit = _from_struct(node, scope)
        if hit is not None:
            found.append(hit)
        stack.extend(reversed(node.named_children))
    found.sort(key=lambda f: f.line)
    return found
