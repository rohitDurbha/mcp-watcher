"""Tools declared as plain dict literals for a hand-written tools/list handler.

Shapes copied from thyn-ai/telys-sdk (telys/mcp.py) and cherridsaid/phases-agents
(phases_agents/server.py).
"""

_WHERE_SCHEMA = {
    "type": "object",
    "description": "optional single-key equality filter",
}
_TARGET_HELP = "Chemin absolu local du projet."
PREFIX = "phases_agents"

TOOLS = [
    {
        "name": "telys_search",
        "description": (
            "Semantic and lexical search over a memory collection. "
            "Use to recall stored notes before answering."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "text query to embed"},
                "where": _WHERE_SCHEMA,
            },
        },
    },
]

TOOL_DETECT = {
    "name": PREFIX + "_detect",
    "description": "Detecte localement le profil " + "borne d'une cible.",
    "input_schema": {
        "type": "object",
        "properties": {"target": {"type": "string", "description": _TARGET_HELP}},
    },
}

TOOL_PARTIAL = {
    "name": "partial",
    "description": HELP_FROM_ELSEWHERE,  # noqa: F821
    "inputSchema": {"type": "object", "properties": {}},
}


def make_tool(name, description, properties):
    # The callers of a helper are the real tools, so this placeholder is left out.
    return {"name": name, "description": description, "inputSchema": properties}


NOT_A_TOOL = {"name": "settings", "description": "A config entry without a schema."}
