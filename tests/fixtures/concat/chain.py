from mcp.server.fastmcp import FastMCP

mcp = FastMCP("chain")

# A long description joined with plus signs, one literal per line.
FETCH_DESCRIPTION = (
    "Part one. "
    + "Part two. "
    + "Part three. "
    + "Part four. "
    + "Part five. "
    + "Part six. "
    + "Part seven. "
    + "Part eight. "
    + "Part nine. "
    + "Part ten. "
    + "Part eleven. "
    + "Part twelve."
)


@mcp.tool(description=FETCH_DESCRIPTION)
def py_fetch(url: str) -> str:
    return url
