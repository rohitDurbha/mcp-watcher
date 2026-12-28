"""A decorator returned by a library call that receives the server instance.

Shape copied from lonniev/taskbooth-mcp and lonniev/taxsort-mcp (server.py).
"""

from fastmcp import FastMCP
from tollbooth.runtime import OperatorRuntime, register_standard_tools

mcp = FastMCP("taskbooth-mcp", instructions="Post and grade tasks.")
runtime = OperatorRuntime(tool_registry={})

tool = register_standard_tools(mcp, "taskbooth", runtime, service_name="taskbooth")
helper = make_helper("taskbooth", runtime)  # noqa: F821


@tool
@runtime.paid_tool("post-task")
async def post_task(title: str, rubric: dict) -> dict:
    """Post a task that someone else can claim and perform."""
    return {}


@helper
async def not_a_tool() -> dict:
    """A helper that never sees the server."""
    return {}
