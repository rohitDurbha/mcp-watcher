# The declarations follow mcp-server-git, mcp-server-fetch and uniprot-mcp-server on PyPI.
from typing import Annotated

from mcp.types import Tool
from pydantic import BaseModel, Field

from limits import MAX_LINES

RepoPath = Annotated[str, Field(description="The path to the Git repository.")]
ContextLines = Annotated[int, Field(ge=0, description=f"Lines to show, at most {MAX_LINES}.")]
path_field = Field(description="Where to save the " + "result.")
NOTE_SCHEMA = {
    "type": "object",
    "properties": {"note": {"type": "string", "description": "Text of the note"}},
}


class Page(BaseModel):
    """One page of results."""

    cursor: str | None = Field(None, description="Cursor from the last call")


class Fetch(Page):
    """Parameters for fetching a URL."""

    url: Annotated[str, Field(description="URL to fetch")]
    raw: bool = False
    again: "Fetch | None" = None


class Settings:
    """Not a model, so the assistant never sees this."""

    token: str = Field("", description="Internal token")


@mcp.tool()
def git_diff(repo_path: RepoPath, context_lines: ContextLines = 3) -> str:
    """Shows changes."""


@mcp.tool()
def save(target: Annotated[str | None, path_field] = None, mode: Annotated[str, "How to save"] = "w"):
    """Saves a file."""


@mcp.tool()
def fetch_many(request: Fetch, settings: Settings, ctx: Context):
    """Fetches pages."""


TOOLS = [
    Tool(name="fetch", description="Fetches a URL.", inputSchema=Fetch.model_json_schema()),
    Tool(name="note", description="Saves a note.", inputSchema=NOTE_SCHEMA),
]
