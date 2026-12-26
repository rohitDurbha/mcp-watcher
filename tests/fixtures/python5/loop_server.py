"""Tools registered in a loop over a literal table, as in acedatacloud/grokmcp."""

from mcp.server.fastmcp import FastMCP

from listed import list_jobs, start_job

READ = {"readOnlyHint": True}


def video_list_models() -> list[str]:
    """List supported video model IDs without generating a video."""
    return []


def create_server() -> FastMCP:
    server = FastMCP("video")
    for tool, hints, title in (
        (video_list_models, READ, "List video models"),
        (start_job, READ, "Start a job"),
        (missing_helper, READ, "Not defined anywhere"),
    ):
        server.add_tool(tool, annotations=hints, title=title)
    return server


def add_listed(server: FastMCP) -> None:
    for fn in JOB_TOOLS:
        server.tool()(fn)
    for fn in load_plugins():
        server.add_tool(fn)


JOB_TOOLS = [list_jobs, *[start_job]]

# The low-level server takes a name and a handler, as in cdimurro/the-exergy-imperative.
RECIPES = (
    ("analyze_system", "system", "Account for energy across connected components."),
    ("unknown_recipe", "other", describe("other")),
)


def create_low_level(server) -> None:
    for name, workflow, description in RECIPES:
        server.add_tool(name, handler(workflow), description=description)
