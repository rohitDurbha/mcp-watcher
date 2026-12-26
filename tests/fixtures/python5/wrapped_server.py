"""Tools registered through a project's own decorator, as in 0xmortuex/acpi-mcp."""

import functools

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("acpi")


def tool(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return fn(*args, **kwargs)

    mcp.tool()(wrapper)
    return fn


@tool
def acpi_load(name: str) -> str:
    """Load the ACPI tables of a running machine under a name."""
    return name


def build(log):
    """A decorator defined inside the builder, as in afsarctg/linux-health-mcp."""
    server = FastMCP("health")

    def audited(fn):
        @functools.wraps(fn)
        def wrapped():
            return fn()

        return server.tool(name=fn.__name__)(wrapped)

    @audited
    def system_overview() -> dict:
        """Load average, CPU count and memory availability."""
        return {}

    return server
