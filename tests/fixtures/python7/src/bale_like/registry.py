"""Collects tool functions from the tool modules; server.py registers them.

Shape copied from sepehr071/bale-mcp and sepehr071/karnameh-mcp (registry.py).
"""

from collections.abc import Callable
from typing import Any

TOOLS: list[tuple[Callable[..., Any], str, bool]] = []
HANDLERS: list[Callable[..., Any]] = []


def tool(title: str, *, sends: bool = False) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Mark an async function as an MCP tool with a human-readable title."""

    def register(fn: Callable[..., Any]) -> Callable[..., Any]:
        TOOLS.append((fn, title, sends))
        return fn

    return register


def handler(fn: Callable[..., Any]) -> Callable[..., Any]:
    """A route handler collected the same way, which is not a tool."""
    HANDLERS.append(fn)
    return fn
