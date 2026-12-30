"""Python 3.14 lets an except clause list several types without parentheses.

Shape copied from gavinlucas/docker-mcp (docker_mcp/server.py) and tejasnasa/illume.
"""

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("modern")


def _domain(func):
    try:
        return func.__module__.split(".")[2]
    except AttributeError, IndexError:
        return None


@mcp.tool()
def container_list(all: bool = False) -> list:
    """List the containers on the daemon, running ones by default."""
    try:
        return []
    except* ValueError, TypeError:
        raise


def _labels(raw):
    try:
        return dict(raw)
    except (TypeError, ValueError) as exc:  # the older spelling stays as it is
        raise RuntimeError(str(exc)) from exc
