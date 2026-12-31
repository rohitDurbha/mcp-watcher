# Shapes from lzsyt/knowledge-brain and djstreet11/rowbase, where a dict keyed by tool name
# holds a tuple per tool and the tool dicts are built while reading its items.
TEXT = {"type": "string", "description": "Exact reference from an earlier search."}
ERRORS = " Returns an error for an unknown reference."

SPECS = {
    "chat_read": ("Read the original message behind a reference." + ERRORS, {"reference": TEXT}, "reference"),
    "history": ("Trace decisions on one topic.", {"topic": {"type": "string"}}, "topic"),
}
TOOLS = [
    {
        "name": name,
        "description": label,
        "inputSchema": {"type": "object", "properties": fields, "required": [key]},
    }
    for name, (label, fields, key) in SPECS.items()
]


def t_guide(a):
    return "guide"


def t_tables(a):
    return "tables"


HANDLERS = {
    "guide": (t_guide, "Guide", "Read this first, once per session.", {}, [], "minimal"),
    "tables": (
        t_tables,
        "List tables",
        "List all tables and views of a connection.",
        {"connection": {"type": "string", "description": "Connection name."}},
        ["connection"],
        "full",
    ),
}


def list_tools(cfg):
    out = []
    for name, (fn, title, desc, props, req, level) in HANDLERS.items():
        if cfg["toolset"] == "minimal" and level != "minimal":
            continue
        out.append(
            {
                "name": name,
                "title": title,
                "description": desc,
                "inputSchema": {"type": "object", "properties": props, "required": req},
            }
        )
    return out
