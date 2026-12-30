"""A decorator factory used as ``@tool()`` from other modules, as in gavinlucas/docker-mcp."""

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("docker")
READONLY = False


def tool(**kwargs):
    def decorator(func):
        target = func
        if READONLY:
            target = _guard(func)
        mcp.tool(annotations={}, **kwargs)(_compact(_translate(target, RuntimeError)))
        return func

    return decorator


def prompt(**kwargs):
    def decorator(func):
        handler = func
        mcp.prompt(**kwargs)(handler)
        return func

    return decorator


def _guard(fn):
    return fn


def _compact(fn):
    return fn


def _translate(fn, error):
    return fn
