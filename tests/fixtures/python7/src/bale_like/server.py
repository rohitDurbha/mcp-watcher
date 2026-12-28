import functools

from mcp.server.fastmcp import FastMCP

from . import inbox  # noqa: F401  (imports register the tools)
from .registry import TOOLS

mcp = FastMCP("bale-like")


def compact(fn):
    @functools.wraps(fn)
    async def run(*args, **kwargs):
        return await fn(*args, **kwargs)

    return run


for fn, title, sends in TOOLS:
    mcp.add_tool(compact(fn), title=title)
