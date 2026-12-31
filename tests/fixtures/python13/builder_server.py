# Shapes from straubventures/hive and abdeltoto/patchwork-filemaker-mcp, where a small
# local function builds each tool dict from its own parameters.
from typing import Callable

SAFE = "Safe to run any time."
NEW_VERSION = "Makes a new version that undo reverses."


def _t(name, desc, props=None, required=None, cmd=None, readonly=False):
    return {
        "name": name,
        "description": desc,
        "inputSchema": {"type": "object", "properties": props or {}, "required": required or []},
        "annotations": {"readOnlyHint": readonly},
        "_cmd": cmd,
    }


def tool(
    name: str,
    title: str,
    description: str,
    properties: dict,
    required: list[str],
    handler: Callable | None,
    read_only: bool = False,
) -> dict:
    """Build one tool entry."""
    return {
        "name": name,
        "title": title,
        "description": description,
        "handler": handler,
        "inputSchema": {"type": "object", "properties": properties, "required": required},
        "annotations": {"readOnlyHint": read_only},
    }


def _schema(desc, kind="string"):
    return {"type": kind, "description": desc}


TOOLS = [
    _t("hive_detect", "What this computer has and what Hive suggests sharing. " + SAFE),
    _t(
        "hive_setup",
        "Choose how much of this computer to share.",
        {"share": {"type": "string", "description": "How much to share, gentle by default."}},
        ["share"],
    ),
    tool(
        "patchwork_open",
        "Open a file",
        description="Open a closed file as a new versioned working copy. " + NEW_VERSION,
        properties={"source": {"type": "string", "description": "Path of the file to open."}},
        required=["source"],
        handler=None,
    ),
    _t(UNKNOWN_NAME, "A name that cannot be known statically."),
]
