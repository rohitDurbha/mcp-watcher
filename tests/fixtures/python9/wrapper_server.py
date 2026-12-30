"""A project decorator usable bare or with options, as in matteoredaelli/mcpad.

The decorator registers a wrapped copy of the function through an inner helper.
"""

import functools

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("directory")


def _audited(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return fn(*args, **kwargs)

    return wrapper


def tool(fn=None, *, destructive=False):
    annotations = {"destructiveHint": True} if destructive else {"readOnlyHint": True}

    def register(func):
        return mcp.tool(_audited(func), annotations=annotations)

    return register if fn is None else register(fn)


@tool
def whoami(domain: str | None = None) -> dict:
    """Report the identity the connection is bound as."""
    return {}


@tool(destructive=True)
def delete_user(name: str) -> dict:
    """Delete one user account from the directory."""
    return {}


def logged(fn=None, *, level="info"):
    def keep(func):
        print(level, func)
        return func

    return keep if fn is None else keep(fn)


@logged(level="debug")
def not_a_tool() -> None:
    """A decorator with options that never registers anything."""
