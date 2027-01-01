"""Static extraction of MCP tools from Go using tree-sitter.

Covers mark3labs/mcp-go (``mcp.NewTool`` with option functions) and the official
go-sdk (``&mcp.Tool{Name: ..., Description: ...}``), and the records and maps that
hand-written servers return from tools/list.
"""

from __future__ import annotations

import re
from functools import cache
from typing import Any

import tree_sitter as ts
import tree_sitter_go as tsgo

from ..models import ParamText
from .common import MAX_DEPTH, Resolved, Scope, concat, decode_escape, text, unresolved, walk
from .found import Found

LANGUAGE = "go"
SUFFIXES = (".go",)
_HELPERS = {"MustTool", "ConvertTool"}
_TRANSLATION_KEY = re.compile(r'"[A-Z][A-Z0-9_]+"')


@cache
def _parser() -> ts.Parser:
    return ts.Parser(ts.Language(tsgo.language()))


def parse(source: bytes) -> Any:
    return _parser().parse(source).root_node


def constants(root: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for decl in root.named_children:
        if decl.type not in ("const_declaration", "var_declaration"):
            continue
        for spec in walk(decl):
            if spec.type not in ("const_spec", "var_spec"):
                continue
            names = [c for c in spec.children_by_field_name("name") if c.type == "identifier"]
            value = spec.child_by_field_name("value")
            if len(names) == 1 and value is not None and len(value.named_children) == 1:
                out[text(names[0])] = value.named_children[0]
    return out


def resolve(node: Any, scope: Scope, depth: int = 0) -> Resolved:
    if depth > MAX_DEPTH:
        return unresolved(text(node))
    kind = node.type
    if kind == "interpreted_string_literal":
        parts = []
        for child in node.named_children:
            if child.type == "escape_sequence":
                parts.append(decode_escape(text(child)))
            else:
                parts.append(text(child))
        return "".join(parts), True
    if kind == "raw_string_literal":
        return text(node)[1:-1].replace("\r", ""), True
    if kind == "parenthesized_expression" and node.named_children:
        return resolve(node.named_children[0], scope, depth + 1)
    if _is_plus(node):
        # A chain of plus signs is one level deep, however many literals it joins.
        return concat([resolve(part, scope, depth + 1) for part in _operands(node)])
    if kind == "identifier":
        hit = scope.lookup(text(node))
        if hit is None:
            return unresolved(text(node))
        return resolve(hit[0], hit[1], depth + 1)
    if kind == "call_expression":
        args = _args(node)
        # Translation helpers such as t("TOOL_X_DESCRIPTION", "default text") fall back
        # to the default text, which is what users see unless overridden.
        if len(args) == 2 and _TRANSLATION_KEY.fullmatch(text(args[0])):
            return resolve(args[1], scope, depth + 1)
    return unresolved(text(node))


def _is_plus(node: Any) -> bool:
    return node.type == "binary_expression" and text(node.child_by_field_name("operator")) == "+"


def _operands(node: Any) -> list[Any]:
    """The operands of a left-nested chain such as ``a + b + c``, in source order."""
    rights = []
    while _is_plus(node):
        rights.append(node.child_by_field_name("right"))
        node = node.child_by_field_name("left")
    return [node, *reversed(rights)]


def _call_name(call: Any) -> str | None:
    func = call.child_by_field_name("function")
    if func is None:
        return None
    if func.type == "selector_expression":
        return text(func.child_by_field_name("field"))
    return text(func) if func.type == "identifier" else None


def _args(call: Any) -> list[Any]:
    node = call.child_by_field_name("arguments")
    return [a for a in node.named_children if a.type != "comment"] if node else []


def _from_new_tool(call: Any, scope: Scope) -> Found | None:
    args = _args(call)
    if not args:
        return None
    name, name_ok = resolve(args[0], scope)
    if not name_ok and not (args[0].type == "identifier" and scope.lookup(text(args[0])) is None):
        return None  # first argument is not a tool name, e.g. a project's own NewTool wrapper
    desc: Resolved = ("", True)
    params: list[ParamText] = []
    for opt in args[1:]:
        if opt.type != "call_expression":
            continue
        opt_name, opt_args = _call_name(opt), _args(opt)
        if opt_name == "WithDescription" and opt_args:
            desc = resolve(opt_args[0], scope)
        elif opt_name and opt_name.startswith("With") and opt_args:
            param = resolve(opt_args[0], scope)[0]
            for inner in opt_args[1:]:
                if inner.type == "call_expression" and _call_name(inner) == "Description":
                    inner_args = _args(inner)
                    if inner_args:
                        params.append(ParamText(param, resolve(inner_args[0], scope)[0]))
    return Found(call.start_point[0] + 1, "go.NewTool", name, *desc, params)


def _from_helper(call: Any, scope: Scope) -> Found | None:
    """Helpers shaped like ``MustTool(name, description, handler, opts...)`` (mcp-grafana)."""
    args = _args(call)
    if len(args) < 3:
        return None
    name, name_ok = resolve(args[0], scope)
    if not name_ok:
        return None
    return Found(call.start_point[0] + 1, "go.MustTool", name, *resolve(args[1], scope), [])


def _literal_type(body: Any) -> Any | None:
    """The type of a ``{ .. }`` literal, also when a slice or map literal leaves it out.

    ``[]tool{{Name: ..}}`` writes the element type once, and each element inherits it.
    """
    parent = body.parent
    if parent is None:
        return None
    if parent.type == "composite_literal":
        return parent.child_by_field_name("type")
    if parent.type != "literal_element":
        return None
    holder = parent.parent
    if holder is not None and holder.type == "keyed_element":
        if holder.named_children and holder.named_children[0] == parent:
            return None  # a literal used as a key
        holder = holder.parent
    if holder is None or holder.type != "literal_value":
        return None
    outer = _literal_type(holder)
    if outer is None:
        return None
    if outer.type in ("slice_type", "array_type", "implicit_length_array_type"):
        return outer.child_by_field_name("element")
    if outer.type == "map_type":
        return outer.child_by_field_name("value")
    return None


def _type_name(node: Any) -> str | None:
    while node is not None and node.type == "pointer_type" and node.named_children:
        node = node.named_children[0]
    if node is None:
        return None
    if node.type == "qualified_type":
        node = node.child_by_field_name("name")
    return text(node) if node is not None and node.type == "type_identifier" else None


def _from_literal(body: Any, scope: Scope) -> Found | None:
    type_node = _literal_type(body)
    if type_node is None:
        return None
    if type_node.type == "map_type":
        return _from_map(body, type_node, scope)
    type_name = _type_name(type_node)
    if type_name is None:
        return None
    fields: dict[str, Any] = {}
    for element in body.named_children:
        pair = _keyed(element)
        if pair is not None and pair[0].type in ("identifier", "field_identifier"):
            fields[text(pair[0])] = pair[1]
    if "Name" not in fields:
        return None
    if type_name != "Tool":
        # A project's own record such as ``toolDef`` counts when it carries a name, a
        # description and an input schema, as a tools/list reply needs.
        if "tool" not in type_name.lower() or not {"Description", "InputSchema"} <= set(fields):
            return None
        name, name_ok = resolve(fields["Name"], scope)
        if not name_ok or not name:
            return None
    else:
        name = resolve(fields["Name"], scope)[0]
    desc = resolve(fields["Description"], scope) if "Description" in fields else ("", True)
    params: list[ParamText] = []
    if "InputSchema" in fields:
        schema = fields["InputSchema"]
        params = _schema_params(schema, scope) or _map_params(schema, scope)
    return Found(body.start_point[0] + 1, "go.Tool", name, *desc, params)


_MAP_SCHEMA_KEYS = ("inputSchema", "input_schema")
_STRING_KINDS = ("interpreted_string_literal", "raw_string_literal")


def _string_pairs(body: Any, scope: Scope) -> dict[str, Any]:
    out = {}
    for element in body.named_children:
        pair = _keyed(element)
        if pair is not None and pair[0].type in _STRING_KINDS:
            out[resolve(pair[0], scope)[0]] = pair[1]
    return out


def _from_map(body: Any, type_node: Any, scope: Scope) -> Found | None:
    """A tool written as ``map[string]any{"name": .., "description": .., "inputSchema": ..}``."""
    key = type_node.child_by_field_name("key")
    if key is None or text(key) != "string":
        return None
    pairs = _string_pairs(body, scope)
    schema = next((pairs[k] for k in _MAP_SCHEMA_KEYS if k in pairs), None)
    if schema is None or "name" not in pairs or "description" not in pairs:
        return None
    name, name_ok = resolve(pairs["name"], scope)
    if not name_ok or not name:
        return None
    desc = resolve(pairs["description"], scope)
    return Found(body.start_point[0] + 1, "go.map", name, *desc, _map_params(schema, scope))


def _map_body(node: Any) -> Any | None:
    if node.type == "composite_literal":
        return node.child_by_field_name("body")
    return node if node.type == "literal_value" else None


def _map_params(schema: Any, scope: Scope, depth: int = 0) -> list[ParamText]:
    """``"properties": {"x": {"description": ..}}`` inside a map schema, in source order."""
    body = _map_body(schema)
    if body is None or depth > MAX_DEPTH:
        return []
    pairs = _string_pairs(body, scope)
    props = _map_body(pairs["properties"]) if "properties" in pairs else None
    out = []
    for name, value in (_string_pairs(props, scope) if props is not None else {}).items():
        inner = _map_body(value)
        fields = _string_pairs(inner, scope) if inner is not None else {}
        if "description" in fields:
            out.append(ParamText(name, resolve(fields["description"], scope)[0]))
        out.extend(_map_params(value, scope, depth + 1))
    return out


def _keyed(node: Any) -> tuple[Any, Any] | None:
    if node.type != "keyed_element" or len(node.named_children) != 2:
        return None
    key, value = (_unwrap_element(c) for c in node.named_children)
    return key, value


def _schema_params(schema: Any, scope: Scope) -> list[ParamText]:
    """Parameter descriptions from a jsonschema.Schema literal: "param": {Description: ...}."""
    out = []
    for node in walk(schema):
        pair = _keyed(node)
        if pair is None or pair[0].type != "interpreted_string_literal":
            continue
        if pair[1].type != "literal_value":
            continue
        for inner in pair[1].named_children:
            field = _keyed(inner)
            if field and field[0].type == "identifier" and text(field[0]) == "Description":
                out.append(ParamText(resolve(pair[0], scope)[0], resolve(field[1], scope)[0]))
    return out


def _unwrap_element(node: Any) -> Any:
    if node.type == "literal_element" and node.named_children:
        return node.named_children[0]
    return node


def extract(root: Any, scope: Scope) -> list[Found]:
    found = []
    for node in walk(root):
        hit = None
        if node.type == "call_expression" and _call_name(node) == "NewTool":
            hit = _from_new_tool(node, scope)
        elif node.type == "call_expression" and _call_name(node) in _HELPERS:
            hit = _from_helper(node, scope)
        elif node.type == "literal_value":
            hit = _from_literal(node, scope)
        if hit is not None:
            found.append(hit)
    return found
