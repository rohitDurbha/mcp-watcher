"""Functions wrapped while they are registered in a loop.

Shapes copied from mihirajmera/posturanet (src/posturanet/mcp/server.py) and
the obsidian_wiki server of ba0b828c, which reads a table of tuples.
"""

from mcp.server.fastmcp import FastMCP


def explain_finding(finding_id: str) -> str:
    """Explain one finding in plain words."""
    return finding_id


def check_change(diff: str) -> str:
    """Check a proposed change against the policy."""
    return diff


def memory_read(title: str) -> str:
    """Read one page of the wiki."""
    return title


def _confine(fn, root):
    return fn


def _surface_errors(fn):
    return fn


TOOLS = (
    ("memory_read", memory_read, "Read a wiki page by its title.", {"readOnlyHint": True}),
)


def build_server(root) -> FastMCP:
    server = FastMCP("posture")
    for fn in (explain_finding, check_change):
        server.tool(annotations={"readOnlyHint": True})(_confine(fn, root))
    return server


def build_wiki(read_only: bool) -> FastMCP:
    server = FastMCP("wiki")
    for name, fn, description, annotations in TOOLS:
        if annotations or not read_only:
            server.tool(name=name, description=description)(_surface_errors(fn))
    return server


def register_one(server, handler) -> None:
    # A wrapped function outside any loop is left alone.
    server.tool()(_surface_errors(handler))
